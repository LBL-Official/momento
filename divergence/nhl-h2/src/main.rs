//! nhl-h2: local NHL goal-shock tracker + Pinnacle-led maker bot. SHADOW / DEMO ONLY.
//! Orders go to demo-api.kalshi.co (hard-coded). Decisions use PRODUCTION public Kalshi quotes, the ESPN NHL scoreboard (verified score,
//! period, clock: slow) and the pinnodds ingestor board (Pinnacle de-vigged fair: the fast signal). Rules: rules.rs.
//! Always records (even with --dry): a 1 Hz tape of live games, every Pinnacle shock, every ESPN score change with its category, and
//! post-signal markouts. State/journal in $NHL_DATA/bot: state.json, live.json, decisions.jsonl, tape/YYYYMMDD.jsonl.
//! Controls: --dry (no orders), file $NHL_DATA/DISARM (no new orders), NHL_BOT_USD (default 10 per game).
mod rules;
use base64::Engine;
use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};
use ed25519_dalek::{pkcs8::DecodePrivateKey, Signer, SigningKey};
use rules::*;
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const DEMO_HOST: &str = "https://demo-api.kalshi.co";
const PROD_PUBLIC: &str = "https://api.elections.kalshi.com/trade-api/v2";
const ESPN: &str = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard";
const MONTHS: [&str; 12] = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
const TICK_S: f64 = 0.5;
const ESPN_EVERY_S: f64 = 2.0;
const KALSHI_EVERY_S: f64 = 1.0;
const ESPN_MAX_AGE_S: f64 = 15.0;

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
    let padded = format!(" {} ", n.split_whitespace().collect::<Vec<_>>().join(" "));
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
    /// Buy NO on `ticker` at `no_price_c`: a post-only ASK (sell YES) at YES price 100 - no_price (verified on demo: outcome_side=no, no_price = 1 - yes price).
    fn buy_no(&self, ticker: &str, no_price_c: i64, count: i64, coid: &str) -> (u16, Value) {
        let b = json!({"ticker": ticker, "client_order_id": coid, "side": "ask", "count": format!("{count}.00"),
            "price": format!("{:.4}", order_yes_price_c(no_price_c) as f64 / 100.0),
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": true, "reduce_only": false});
        self.call("POST", "/portfolio/events/orders", Some(&b))
    }
    /// Passive exit of a NO position: a post-only, reduce-only BID (buy YES) at YES price 100 - exit NO price. Never takes liquidity.
    fn sell_no_passive(&self, ticker: &str, exit_no_c: i64, count: i64, coid: &str) -> (u16, Value) {
        let b = json!({"ticker": ticker, "client_order_id": coid, "side": "bid", "count": format!("{count}.00"),
            "price": format!("{:.4}", order_yes_price_c(exit_no_c) as f64 / 100.0),
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": true, "reduce_only": true});
        self.call("POST", "/portfolio/events/orders", Some(&b))
    }
    fn cancel(&self, oid: &str) -> (u16, Value) { self.call("DELETE", &format!("/portfolio/events/orders/{oid}"), None) }
    fn order(&self, oid: &str) -> (u16, Value) { self.call("GET", &format!("/portfolio/orders/{oid}"), None) }
}

// ---------------------------------------------------------------- feeds
#[derive(Clone, Debug)]
struct Game { key: String, home: String, away: String, state: String, period: i64, remaining: f64, hs: i64, as_: i64, clock: String }

fn event_ticker(home: &str, away: &str, start: &str) -> Option<String> {
    use chrono::Datelike;
    let n = NaiveDateTime::parse_from_str(start, "%Y-%m-%dT%H:%MZ").ok()?;
    let et = Utc.from_utc_datetime(&n).with_timezone(&chrono_tz::America::New_York);
    Some(format!("KXNHLGAME-{:02}{}{:02}{}{}", et.year() % 100, MONTHS[et.month0() as usize], et.day(), away, home))
}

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
        let Some(key) = event_ticker(&h, &a, e["date"].as_str().unwrap_or("")) else { continue };
        out.push(Game { key, home: h, away: a, state: st["type"]["state"].as_str().unwrap_or("").into(), period: st["period"].as_i64().unwrap_or(0),
            remaining: st["clock"].as_f64().unwrap_or(0.0), hs, as_, clock: st["displayClock"].as_str().unwrap_or("").into() });
    }
    Ok(out)
}

#[derive(Clone, Debug)]
struct Quote { ticker: String, bid_c: i64, ask_c: i64, bid_sz: f64, ask_sz: f64 }
type Quotes = HashMap<String, HashMap<String, Quote>>;

fn kalshi_quotes(agent: &ureq::Agent) -> Result<Quotes, String> {
    let mut out: Quotes = HashMap::new();
    let mut cursor = String::new();
    for _ in 0..6 {
        let url = format!("{PROD_PUBLIC}/markets?series_ticker=KXNHLGAME&status=open&limit=200{}", if cursor.is_empty() { String::new() } else { format!("&cursor={cursor}") });
        let d = http_get(agent, &url)?;
        for m in d["markets"].as_array().unwrap_or(&vec![]) {
            let f = |k: &str| m[k].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0);
            let t = m["ticker"].as_str().unwrap_or("");
            out.entry(m["event_ticker"].as_str().unwrap_or("").into()).or_default().insert(t.rsplit('-').next().unwrap_or("").to_string(),
                Quote { ticker: t.into(), bid_c: (f("yes_bid_dollars") * 100.0).round() as i64, ask_c: (f("yes_ask_dollars") * 100.0).round() as i64,
                        bid_sz: f("yes_bid_size_fp"), ask_sz: f("yes_ask_size_fp") });
        }
        cursor = d["cursor"].as_str().unwrap_or("").to_string();
        if cursor.is_empty() { break; }
    }
    Ok(out)
}

#[derive(Clone, Debug)]
struct PinLive { p_home: f64, rt: f64, pscore: Option<(i64, i64)> }
struct Pin { live: HashMap<(String, String), PinLive>, pre: HashMap<(String, String), f64> }

fn read_pin(data: &Path) -> Pin {
    let mut best: Option<(SystemTime, Value)> = None;
    for p in ["ingest/run/board.json", "hz/run/board.json"] {
        let path = data.join(p);
        if let (Ok(md), Ok(s)) = (fs::metadata(&path), fs::read_to_string(&path)) {
            if let (Ok(m), Ok(v)) = (md.modified(), serde_json::from_str::<Value>(&s)) { if best.as_ref().map_or(true, |b| m > b.0) { best = Some((m, v)); } }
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
        if ev["event_type"] == "live" {
            let ps = match (ev["state"]["home"]["score"].as_i64(), ev["state"]["away"]["score"].as_i64()) { (Some(x), Some(y)) => Some((x, y)), _ => None };
            pin.live.insert(key, PinLive { p_home: p, rt: ev["_rt"].as_f64().unwrap_or(0.0), pscore: ps });
        } else { pin.pre.insert(key, p); }
    }
    pin
}

// ---------------------------------------------------------------- context
struct Ctx {
    data: PathBuf, bot: PathBuf, dry: bool, usd: f64, demo: Option<Demo>, agent: ureq::Agent, state: Value,
    games: Vec<Game>, last_espn: f64, espn_ok: Option<f64>, prev_scores: HashMap<String, (i64, i64)>,
    quotes: Quotes, last_kq: f64, kq_ok: Option<f64>,
    hist: HashMap<String, Vec<(f64, f64)>>, last_rt: HashMap<String, f64>, last_shock: HashMap<String, f64>,
    last_log: HashMap<String, f64>, last_orders: HashMap<String, f64>, last_trades: HashMap<String, f64>,
}

impl Ctx {
    fn journal(&mut self, kind: &str, mut row: Value) {
        row["ts"] = json!((now() * 1000.0).round() / 1000.0);
        row["kind"] = json!(kind);
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(self.bot.join("decisions.jsonl")) { let _ = writeln!(f, "{row}"); }
        println!("[nhl-h2] {kind} {}", row.as_object().map(|o| o.iter().filter(|(k, _)| !["ts", "kind", "tape"].contains(&k.as_str())).map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join(" ")).unwrap_or_default());
    }
    fn throttled(&mut self, key: &str, secs: f64) -> bool {
        let t = now();
        if self.last_log.get(key).map_or(true, |l| t - l >= secs) { self.last_log.insert(key.into(), t); true } else { false }
    }
    fn save(&self) {
        let tmp = self.bot.join("state.tmp");
        if fs::write(&tmp, serde_json::to_string_pretty(&self.state).unwrap()).is_ok() { let _ = fs::rename(&tmp, self.bot.join("state.json")); }
    }
    fn tape(&self, row: &Value) {
        let day = Utc::now().format("%Y%m%d").to_string();
        let dir = self.bot.join("tape");
        let _ = fs::create_dir_all(&dir);
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(dir.join(format!("{day}.jsonl"))) { let _ = writeln!(f, "{row}"); }
    }
    fn game(&self, key: &str) -> Option<Game> { self.games.iter().find(|g| g.key == key).cloned() }
    fn opp_quote(&self, g: &Game, dog: Side) -> Option<Quote> {
        let opp = if dog == Side::Home { &g.away } else { &g.home };
        self.quotes.get(&g.key).and_then(|m| m.get(opp)).cloned()
    }
    fn side_code<'a>(&self, g: &'a Game, s: Side) -> &'a str { if s == Side::Home { &g.home } else { &g.away } }
}

fn qj(q: &Option<Quote>) -> Value { q.as_ref().map_or(Value::Null, |q| json!({"b": q.bid_c, "a": q.ask_c, "bs": q.bid_sz, "as": q.ask_sz})) }
fn opp_of(q: &Option<Quote>) -> Option<Opp> { q.as_ref().map(|q| Opp { yes_bid_c: q.bid_c, yes_ask_c: q.ask_c }) }
fn fair_dog(p_home: f64, dog: Side) -> f64 { if dog == Side::Home { p_home } else { 1.0 - p_home } }
fn parse_iso(s: &str) -> Option<f64> { DateTime::parse_from_rfc3339(s).ok().map(|d| d.timestamp_millis() as f64 / 1000.0) }

// ---------------------------------------------------------------- score changes: catalog rows for the A/B study
fn score_change(c: &mut Ctx, g: &Game, prev: (i64, i64), pin_p: Option<(f64, f64)>) {
    let pre = c.state["pre"][&g.key]["p_home"].as_f64();
    let dog = pre.and_then(underdog);
    let (dh, da) = (g.hs - prev.0, g.as_ - prev.1);
    let scorer = if dh > 0 && da == 0 { Some(Side::Home) } else if da > 0 && dh == 0 { Some(Side::Away) } else { None };
    let (mut cat, mut dog_before, mut dog_after) = ("MULTI_OR_REVERSAL".to_string(), None, None);
    if let (Some(d), Some(s)) = (dog, scorer) {
        let (lb, la) = (lead(d, prev.0, prev.1), lead(d, g.hs, g.as_));
        dog_before = Some(lb); dog_after = Some(la);
        cat = if s == d && lb == 1 && la == 2 { "TARGET_DOG_1_TO_2".into() }
            else if s == d && lb == 0 && la == 1 { "DOG_TAKES_LEAD".into() }
            else if la == 0 { "TIES".into() }
            else if s != d && lead(s, prev.0, prev.1) == 1 && lead(s, g.hs, g.as_) == 2 { "FAV_1_TO_2".into() }
            else if s == d { "DOG_OTHER".into() } else { "FAV_OTHER".into() };
    } else if dog.is_none() { cat = "NO_PRE_LINE".into(); }
    let dogq = dog.map(|d| c.opp_quote(g, d));
    let row = json!({"game": g.key, "from": [prev.0, prev.1], "to": [g.hs, g.as_], "period": g.period, "clock": g.clock, "remaining_s": g.remaining, "category": cat,
        "underdog": dog.map(|d| c.side_code(g, d).to_string()), "scorer": scorer.map(|s| c.side_code(g, s).to_string()), "dog_lead_before": dog_before, "dog_lead_after": dog_after,
        "espn_seen_ts": now(), "pin_fair_home": pin_p.map(|x| x.0), "pin_age_s": pin_p.map(|x| x.1), "opp_of_dog_quote": dogq.map(|q| qj(&q))});
    c.journal("SCORE_CHANGE", row);
}

// ---------------------------------------------------------------- order helpers
fn refresh_order(c: &mut Ctx, key: &str, force: bool) {
    let t = now();
    if !force && c.last_orders.get(key).map_or(false, |l| t - l < 5.0) { return; }
    c.last_orders.insert(key.into(), t);
    let Some(oid) = c.state["games"][key]["order_id"].as_str().map(String::from) else { return };
    let Some(demo) = c.demo.as_ref() else { return };
    let (code, resp) = demo.order(&oid);
    if code != 200 { return; }
    let o = &resp["order"];
    let fill = o["fill_count_fp"].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0);
    let old = c.state["games"][key]["fill"].as_f64().unwrap_or(0.0);
    c.state["games"][key]["status"] = json!(o["status"].as_str().unwrap_or(""));
    c.state["games"][key]["fill"] = json!(fill);
    if fill > old {
        c.journal("FILL_DEMO", json!({"game": key, "fill": fill, "note": "demo fill = API mechanics only, not evidence"}));
        post_exit(c, key, fill - old);
    }
}

/// After a (demo) fill: rest a passive exit for the newly filled quantity at the convergence target. Exits never chase and never cross.
fn post_exit(c: &mut Ctx, key: &str, qty: f64) {
    let (Some(bid), Some(fair)) = (c.state["games"][key]["bid_c"].as_i64(), c.state["games"][key]["fair_no"].as_f64()) else { return };
    let fair_now = c.state["games"][key]["fair_now"].as_f64().unwrap_or(fair);
    let Some(exit_c) = exit_no_price_c(bid, fair_now.max(fair)) else { c.journal("EXIT_SKIPPED", json!({"game": key, "why": "no room: hold to settlement"})); return };
    let ticker = c.state["games"][key]["ticker"].as_str().unwrap_or("").to_string();
    let coid = format!("nhl-gx-{}-{}", (now() * 1000.0) as u64, exit_c);
    let n = qty.floor() as i64;
    if n < 1 { return; }
    let Some(demo) = c.demo.as_ref() else { return };
    let (code, resp) = demo.sell_no_passive(&ticker, exit_c, n, &coid);
    let rec = json!({"exit_no_c": exit_c, "count": n, "http": code, "order_id": resp["order_id"], "resp": if code == 200 || code == 201 { Value::Null } else { resp.clone() }, "ts": now()});
    if let Some(a) = c.state["games"][key]["exits"].as_array_mut() { a.push(rec.clone()); } else { c.state["games"][key]["exits"] = json!([rec.clone()]); }
    c.journal("EXIT_POSTED", json!({"game": key, "exit_no_c": exit_c, "count": n, "http": code, "order_id": resp["order_id"], "resp": rec["resp"]}));
}

fn cancel_order(c: &mut Ctx, key: &str, reason: &str) {
    let mut call = None;
    if let (Some(oid), Some(demo)) = (c.state["games"][key]["order_id"].as_str().map(String::from), c.demo.as_ref()) {
        let st = c.state["games"][key]["status"].as_str().unwrap_or("").to_string();
        if !matches!(st.as_str(), "canceled" | "executed") { call = Some(demo.cancel(&oid).0); }
    }
    c.state["games"][key]["cancelled"] = json!({"reason": reason, "ts": now(), "http": call});
    c.state["games"][key]["closed"] = json!(true);
    c.journal("CANCEL", json!({"game": key, "reason": reason, "http": call}));
    refresh_order(c, key, true);
}

/// Optimistic simulated fill from PRODUCTION public prints: a taker buying YES of the opponent at >= our ask-equivalent price would have hit us (queue ignored).
fn poll_sim_fill(c: &mut Ctx, key: &str) {
    let t = now();
    if c.last_trades.get(key).map_or(false, |l| t - l < 3.0) { return; }
    c.last_trades.insert(key.into(), t);
    let g = &c.state["games"][key];
    let (Some(ticker), Some(posted), Some(bid)) = (g["ticker"].as_str().map(String::from), g["posted_ts"].as_f64(), g["bid_c"].as_i64()) else { return };
    let ycut = order_yes_price_c(bid);
    let Ok(d) = http_get(&c.agent, &format!("{PROD_PUBLIC}/markets/trades?ticker={ticker}&min_ts={}&limit=200", posted.floor() as i64)) else { return };
    let (mut qty, mut first) = (0.0, f64::MAX);
    for tr in d["trades"].as_array().unwrap_or(&vec![]) {
        let yp = tr["yes_price_dollars"].as_str().and_then(|s| s.parse::<f64>().ok()).map(|x| (x * 100.0).round() as i64).unwrap_or(0);
        let ts = tr["created_time"].as_str().and_then(parse_iso).unwrap_or(0.0);
        if tr["taker_side"] == "yes" && yp >= ycut && ts >= posted {
            qty += tr["count_fp"].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0);
            first = first.min(ts);
        }
    }
    // simulated passive exit after the simulated fill: a taker SELLING YES of the opponent at <= our exit YES price would have hit our resting bid
    if let (Some(sf), Some(fair)) = (c.state["games"][key]["sim_first_ts"].as_f64(), c.state["games"][key]["fair_no"].as_f64()) {
        if let Some(exit_c) = exit_no_price_c(bid, fair) {
            let yx = order_yes_price_c(exit_c);
            let mut xq = 0.0;
            for tr in d["trades"].as_array().unwrap_or(&vec![]) {
                let yp = tr["yes_price_dollars"].as_str().and_then(|s| s.parse::<f64>().ok()).map(|x| (x * 100.0).round() as i64).unwrap_or(0);
                let ts = tr["created_time"].as_str().and_then(parse_iso).unwrap_or(0.0);
                if tr["taker_side"] == "no" && yp <= yx && ts > sf { xq += tr["count_fp"].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0); }
            }
            let oldx = c.state["games"][key]["sim_exit_qty"].as_f64().unwrap_or(0.0);
            if xq > oldx { c.state["games"][key]["sim_exit_qty"] = json!(xq); c.journal("SIM_EXIT_PRINT", json!({"game": key, "exit_no_c": exit_c, "print_qty": xq, "entry_no_c": bid, "gross_c_per_contract": exit_c - bid, "note": "optimistic: queue ignored; fees not included"})); }
        }
    }
    let old = c.state["games"][key]["sim_qty"].as_f64().unwrap_or(0.0);
    if qty > old {
        c.state["games"][key]["sim_qty"] = json!(qty);
        if old == 0.0 { c.state["games"][key]["sim_first_ts"] = json!(first); }
        c.journal("SIM_FILL_PRINT", json!({"game": key, "print_qty": qty, "first_print_after_post_s": first - posted, "note": "optimistic: queue position ignored"}));
    }
}

// ---------------------------------------------------------------- tick
fn tick(c: &mut Ctx) -> Result<(), String> {
    let t = now();
    // ---- ESPN (slow, verified score)
    if t - c.last_espn >= ESPN_EVERY_S {
        c.last_espn = t;
        match espn_games(&c.agent) {
            Ok(games) => {
                c.espn_ok = Some(t);
                let pin = read_pin(&c.data);
                for g in &games {
                    if let Some(prev) = c.prev_scores.get(&g.key).copied() {
                        if prev != (g.hs, g.as_) && g.state == "in" {
                            let pk = (g.home.clone(), g.away.clone());
                            let pp = pin.live.get(&pk).map(|p| (p.p_home, t - p.rt));
                            score_change(c, g, prev, pp);
                        }
                    }
                    c.prev_scores.insert(g.key.clone(), (g.hs, g.as_));
                }
                c.games = games;
            }
            Err(e) => { if c.throttled("espn_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "espn"})); } }
        }
    }
    let espn_age = c.espn_ok.map(|x| t - x);
    // ---- Pinnacle (fast)
    let pin = read_pin(&c.data);
    // ---- Kalshi production quotes (1 Hz) + tape
    if t - c.last_kq >= KALSHI_EVERY_S {
        c.last_kq = t;
        match kalshi_quotes(&c.agent) {
            Ok(q) => { c.quotes = q; c.kq_ok = Some(t); }
            Err(e) => { if c.throttled("k_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "kalshi"})); } }
        }
        let games = c.games.clone();
        for g in games.iter().filter(|g| g.state == "in") {
            let pk = (g.home.clone(), g.away.clone());
            let lv = pin.live.get(&pk);
            let evq = c.quotes.get(&g.key);
            let qq = |code: &str| qj(&evq.and_then(|m| m.get(code)).cloned());
            let row = json!({"t": t, "ev": g.key, "st": g.state, "p": g.period, "clk": g.remaining, "hs": g.hs, "as": g.as_, "espn_age": espn_age,
                "pre": c.state["pre"][&g.key]["p_home"], "pin": lv.map(|p| json!({"p_home": p.p_home, "rt": p.rt, "age": t - p.rt, "ps": p.pscore})),
                "k": {"home": qq(&g.home), "away": qq(&g.away)}});
            c.tape(&row);
        }
    }
    let games = c.games.clone();
    let mut rows = vec![];
    for g in &games {
        let pk = (g.home.clone(), g.away.clone());
        // pregame closing line: last prematch Pinnacle fair before the game starts (frozen once live)
        if g.state == "pre" || c.state["pre"].get(&g.key).is_none() {
            if let Some(p) = pin.pre.get(&pk) { c.state["pre"][&g.key] = json!({"p_home": p, "ts": t}); }
        }
        let pre = c.state["pre"][&g.key]["p_home"].as_f64();
        let live = pin.live.get(&pk).cloned();
        if g.state == "in" {
            if let Some(l) = &live {
                if c.last_rt.get(&g.key).map_or(true, |r| l.rt > *r) {
                    c.last_rt.insert(g.key.clone(), l.rt);
                    let h = c.hist.entry(g.key.clone()).or_default();
                    h.push((l.rt, l.p_home));
                    while h.first().map_or(false, |x| l.rt - x.0 > 120.0) { h.remove(0); }
                }
            }
        }
        let pin_age = live.as_ref().map(|l| t - l.rt);
        let dog = pre.and_then(underdog);
        let entered = c.state["games"].get(&g.key).is_some();
        let mut reason = if g.state != "in" { format!("GAME_{}", g.state.to_uppercase()) } else { "WATCH".to_string() };
        let mut shock_dbg = Value::Null;

        // ---- shocks (journal every one, any side; this is the A/B sample)
        if g.state == "in" {
            let hist = c.hist.get(&g.key).cloned().unwrap_or_default();
            for side in [Side::Home, Side::Away] {
                let Some(sh) = shock(&hist, side) else { continue };
                shock_dbg = json!({"side": c.side_code(g, side), "delta_pp": (sh.delta * 1000.0).round() / 10.0, "dt_s": sh.dt_s});
                let is_dog = dog == Some(side);
                let inputs = Inputs { period: g.period, remaining_s: g.remaining, pre_p_home: pre, hs: g.hs, as_: g.as_, shock_side: Some(side),
                    fair_underdog: live.as_ref().map(|l| fair_dog(l.p_home, dog.unwrap_or(side))), pin_age_s: pin_age, opp: dog.and_then(|d| opp_of(&c.opp_quote(g, d))) };
                let ev = evaluate(&inputs, c.usd);
                let stale_espn = espn_age.map_or(true, |a| a > ESPN_MAX_AGE_S);
                let kkey = format!("{}:{}", g.key, c.side_code(g, side));
                if c.last_shock.get(&kkey).map_or(true, |l| t - l >= SHOCK_COOLDOWN_S) {
                    c.last_shock.insert(kkey.clone(), t);
                    let tape = json!({"hist": hist.iter().rev().take(12).collect::<Vec<_>>()});
                    c.journal("PIN_SHOCK", json!({"game": g.key, "side": c.side_code(g, side), "is_underdog": is_dog, "from": sh.from, "to": sh.to, "delta_pp": sh.delta * 100.0,
                        "dt_s": sh.dt_s, "pin_rt": live.as_ref().map(|l| l.rt), "pin_age_s": pin_age, "pin_score": live.as_ref().and_then(|l| l.pscore), "espn_score": [g.hs, g.as_],
                        "period": g.period, "remaining_s": g.remaining, "espn_age_s": espn_age, "eligible": ev.reason, "dog_quote_opp": qj(&dog.and_then(|d| c.opp_quote(g, d))), "tape": tape}));
                }
                if !is_dog || entered { continue; }
                reason = if stale_espn { "ESPN_STALE".into() } else { ev.reason.clone() };
                if !ev.ok || stale_espn { continue; }
                // ---- candidate: confirm on a FRESH production book before posting
                if let Ok(q) = kalshi_quotes(&c.agent) { c.quotes = q; c.kq_ok = Some(now()); }
                let d = dog.unwrap();
                let opp_q = c.opp_quote(g, d);
                let inputs2 = Inputs { opp: opp_of(&opp_q), pin_age_s: live.as_ref().map(|l| now() - l.rt), ..inputs.clone() };
                let ev2 = evaluate(&inputs2, c.usd);
                if !ev2.ok { reason = format!("FRESH_{}", ev2.reason); c.journal("SKIP", json!({"game": g.key, "reason": reason, "first": ev.reason})); continue; }
                let bid = ev2.bid_c.unwrap();
                let oq = opp_q.clone().unwrap();
                let plan = json!({"ticker": oq.ticker, "underdog": c.side_code(g, d), "opponent": c.side_code(g, d.other()), "no_bid_c": bid, "yes_price_c": order_yes_price_c(bid), "count": ev2.count,
                    "fair_no": ev2.fair_no, "div_pp": ev2.div.map(|x| x * 100.0), "opp_yes_bid": oq.bid_c, "opp_yes_ask": oq.ask_c, "no_bid_best": 100 - oq.ask_c, "no_ask_best": 100 - oq.bid_c,
                    "shock": shock_dbg, "pin_age_s": inputs2.pin_age_s, "signal_ts": t, "usd": c.usd, "policy": "C: fair - 2c, capped passive"});
                if Path::new(&c.data.join("DISARM")).exists() {
                    if c.throttled(&format!("{}:DISARM", g.key), 30.0) { c.journal("SKIP", json!({"game": g.key, "reason": "DISARM", "plan": plan})); }
                    continue;
                }
                let tsend = now();
                c.state["games"][&g.key] = json!({"ticker": oq.ticker, "underdog": c.side_code(g, d), "opponent": c.side_code(g, d.other()), "dog_home": d == Side::Home,
                    "posted_ts": tsend, "signal_ts": t, "bid_c": bid, "count": ev2.count, "fair_no": ev2.fair_no, "lead_at_post": 1, "confirmed_ts": null,
                    "markouts": [], "dry": c.dry, "closed": c.dry, "status": "pending", "fill": 0.0});
                c.save();
                if c.dry { c.journal("WOULD_BUY_NO", plan); continue; }
                c.journal("BUY_NO", plan);
                let coid = format!("nhl-gs-{}-{}", (tsend * 1000.0) as u64, bid);
                let (code, resp) = c.demo.as_ref().unwrap().buy_no(&oq.ticker, bid, ev2.count, &coid);
                let tack = now();
                c.state["games"][&g.key]["send_ts"] = json!(tsend);
                c.state["games"][&g.key]["ack_ts"] = json!(tack);
                c.state["games"][&g.key]["http"] = json!(code);
                if (code == 200 || code == 201) && resp["order_id"].is_string() {
                    c.state["games"][&g.key]["order_id"] = resp["order_id"].clone();
                    c.state["games"][&g.key]["status"] = json!("resting");
                } else {
                    c.state["games"][&g.key]["status"] = json!("rejected"); c.state["games"][&g.key]["closed"] = json!(true); c.state["games"][&g.key]["resp"] = resp.clone();
                }
                c.journal("BUY_NO_SENT", json!({"game": g.key, "http": code, "order_id": resp["order_id"], "ack_ms": ((tack - tsend) * 1000.0).round(), "signal_to_send_ms": ((tsend - t) * 1000.0).round()}));
                c.save();
            }
        }

        // ---- manage the position (also while dry: shadow markouts)
        let entered_now = c.state["games"].get(&g.key).is_some();
        if entered_now {
            let posted = c.state["games"][&g.key]["posted_ts"].as_f64().unwrap_or(t);
            let d = if c.state["games"][&g.key]["dog_home"] == json!(true) { Side::Home } else { Side::Away };
            let lead_now = lead(d, g.hs, g.as_);
            if c.state["games"][&g.key]["confirmed_ts"].is_null() && lead_now == 2 {
                c.state["games"][&g.key]["confirmed_ts"] = json!(t);
                c.journal("ESPN_CONFIRMED", json!({"game": g.key, "espn_lag_after_post_s": t - posted, "espn_age_s": espn_age}));
            }
            let opp_q = c.opp_quote(g, d);
            let fair = live.as_ref().map(|l| fair_dog(l.p_home, d));
            let bid_c = c.state["games"][&g.key]["bid_c"].as_i64().unwrap_or(0);
            if let Some(f) = fair { c.state["games"][&g.key]["fair_now"] = json!(f); }
            let open = c.state["games"][&g.key]["closed"] != json!(true);
            if open {
                let m = ManageInputs { now: t, posted_ts: posted, bid_c, game_state: g.state.clone(), period: g.period, remaining_s: g.remaining, lead_now,
                    lead_at_post: c.state["games"][&g.key]["lead_at_post"].as_i64().unwrap_or(1), confirmed_ts: c.state["games"][&g.key]["confirmed_ts"].as_f64(),
                    fair_underdog: fair, pin_age_s: pin_age, opp: opp_of(&opp_q) };
                if let Some(r) = cancel_reason(&m) { cancel_order(c, &g.key, r); } else { refresh_order(c, &g.key, false); poll_sim_fill(c, &g.key); }
            }
            // shadow bookkeeping continues after the entry is cancelled/dry (sim fills and exits are measured on production prints)
            if !open && t - posted < 1900.0 && g.state != "post" { poll_sim_fill(c, &g.key); }
            if g.state == "post" && c.state["games"][&g.key]["exits_cancelled"].is_null() {
                if let Some(arr) = c.state["games"][&g.key]["exits"].as_array().cloned() {
                    for x in arr { if let (Some(oid), Some(d)) = (x["order_id"].as_str(), c.demo.as_ref()) { let _ = d.cancel(oid); } }
                }
                c.state["games"][&g.key]["exits_cancelled"] = json!(t);
            }
            // post-signal markouts (production quotes), regardless of order outcome
            for h in MARKOUT_S {
                let done = c.state["games"][&g.key]["markouts"].as_array().map_or(false, |a| a.iter().any(|x| x["h"].as_f64() == Some(h)));
                let sig = c.state["games"][&g.key]["signal_ts"].as_f64().unwrap_or(posted);
                if !done && t - sig >= h && t - sig < h + 5.0 {
                    let row = json!({"h": h, "t": t, "opp": qj(&opp_q), "no_mid": opp_of(&opp_q).filter(|o| o.valid()).map(|o| o.no_mid()), "fair_dog": fair, "bid_c": bid_c});
                    if let Some(a) = c.state["games"][&g.key]["markouts"].as_array_mut() { a.push(row.clone()); }
                    c.journal("MARKOUT", json!({"game": g.key, "h": h, "no_mid": row["no_mid"], "fair_dog": fair, "bid_c": bid_c, "opp": row["opp"]}));
                }
            }
        }
        rows.push(json!({"event": g.key, "home": g.home, "away": g.away, "state": g.state, "period": g.period, "clock": g.clock, "hs": g.hs, "as": g.as_,
            "underdog": dog.map(|d| c.side_code(g, d)), "pre_p_home": pre, "pin_fair_home": live.as_ref().map(|l| l.p_home), "pin_age_s": pin_age,
            "pin_score": live.as_ref().and_then(|l| l.pscore), "shock": shock_dbg, "reason": if entered_now { "ENTERED".to_string() } else { reason }, "entered": entered_now}));
    }
    let tmp = c.bot.join("live.tmp");
    if fs::write(&tmp, json!({"ts": t, "espn_age_s": espn_age, "kalshi_age_s": c.kq_ok.map(|x| t - x), "games": rows}).to_string()).is_ok() { let _ = fs::rename(&tmp, c.bot.join("live.json")); }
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
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(8)).build();
    let demo = if dry { None } else {
        let d = Demo::load(&home).unwrap_or_else(|e| { eprintln!("{e}"); std::process::exit(1) });
        let (code, b) = d.call("GET", "/portfolio/balance", None);
        if code != 200 { eprintln!("demo auth failed: {code} {b}"); std::process::exit(1); }
        println!("[nhl-h2] start mode=DEMO balance={} usd_per_position={usd}", b["balance_dollars"]);
        Some(d)
    };
    if dry { println!("[nhl-h2] start mode=DRY usd_per_position={usd}"); }
    let state: Value = fs::read_to_string(bot.join("state.json")).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(json!({}));
    let mut c = Ctx { data, bot, dry, usd, demo, agent, state, games: vec![], last_espn: 0.0, espn_ok: None, prev_scores: HashMap::new(), quotes: HashMap::new(),
        last_kq: 0.0, kq_ok: None, hist: HashMap::new(), last_rt: HashMap::new(), last_shock: HashMap::new(), last_log: HashMap::new(), last_orders: HashMap::new(), last_trades: HashMap::new() };
    for k in ["games", "pre"] { if !c.state[k].is_object() { c.state[k] = json!({}); } }
    let _ = VecDeque::<u8>::new();
    let mut errs = 0u32;
    loop {
        let r = tick(&mut c);
        let last_err = match r { Ok(()) => { errs = 0; None } Err(e) => { errs += 1; if matches!(errs, 1 | 10 | 100) { c.journal("ERROR", json!({"err": e})); } Some(e) } };
        c.state["hb"] = json!({"ts": now(), "pid": std::process::id(), "dry": c.dry, "armed": !c.data.join("DISARM").exists(), "err": last_err, "engine": "nhl-h2-goalshock-rust"});
        c.save();
        std::thread::sleep(Duration::from_secs_f64(if errs == 0 { TICK_S } else { (TICK_S * 2.0 * errs as f64).min(30.0) }));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn teams() { assert_eq!(team_code("Tampa Bay Lightning"), Some("TB")); assert_eq!(team_code("Utah Mammoth"), Some("UTA")); assert_eq!(team_code("Quebec Remparts"), None); assert_eq!(espn_code("UTAH"), "UTA"); }
    #[test] fn ticker() { assert_eq!(event_ticker("BUF", "TB", "2026-11-12T00:00Z").unwrap(), "KXNHLGAME-26NOV11TBBUF"); }
    #[test] fn fair() { assert!((fair_dog(0.3, Side::Home) - 0.3).abs() < 1e-12); assert!((fair_dog(0.3, Side::Away) - 0.7).abs() < 1e-12); }
}
