//! FASTPUCK Goal Shock (nhl-h2): local Pinnacle-led NHL maker engine. SHADOW by default; Kalshi DEMO orders only with an explicit switch; production unreachable.
//! Signal = Pinnacle repricing of the pregame underdog (ingestor board, fast). ESPN (slow) only supplies the pre-shock verified score and confirms later.
//! Kalshi decisions use PRODUCTION public quotes; demo orders go to demo-api.kalshi.co (hard-coded). Modules: fees, policy (quote A/B/C, exits, ledger math), rules.
//! Always records: 1 Hz tape, every Pinnacle shock, every ESPN score change with category, markouts 1/5/10/30/60/180 s, shadow fills/exits, final ledger.
//! Files in $NHL_DATA/bot: state.json, live.json, decisions.jsonl, ledger.jsonl, tape/YYYYMMDD.jsonl. Kill switches: file $NHL_DATA/DISARM, stale Pinnacle/Kalshi feeds.
//! Env (frozen per experiment): NHL_SHOCK_PP, NHL_MIN_DIV, NHL_NET_EDGE_C, NHL_BUFFER_C, NHL_MAKER_FEE_RATE, NHL_QUOTE_POLICY(A|B|C), NHL_EXIT_POLICY, NHL_EXEC_LATENCY_MS, NHL_BOT_USD (<= 10).
mod book;
mod fees;
mod lifecycle;
mod policy;
mod replay;
mod rules;
mod ws;
mod wsio;
use base64::Engine;
use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};
use ed25519_dalek::{pkcs8::DecodePrivateKey, Signer, SigningKey};
use policy::*;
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
const TICK_S: f64 = 0.1;          // event loop period: SSE drops and WebSocket frames are consumed at this cadence
const WS_FRESH_S: f64 = 3.0;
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
        let sig = base64::engine::general_purpose::STANDARD.encode(self.key.sign(format!("{ts}{method}{}", full.split('?').next().unwrap()).as_bytes()).to_bytes());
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
    /// Passive exit of a NO position: a post-only GTC BID (buy YES) at YES price 100 - exit NO price. VERIFIED on demo: `reduce_only` is accepted ONLY on IOC orders (a GTC
    /// reduce-only order is refused), a plain YES buy nets the NO position (netting off: position_fp -1 -> 0), and a post-only bid at/over the ask is refused ("post only cross").
    /// Quantity is therefore capped to the filled NO quantity by the caller; the order is cancelled at game end so it can never open a YES position.
    fn sell_no_passive(&self, ticker: &str, exit_no_c: i64, count: i64, coid: &str) -> (u16, Value) {
        let b = json!({"ticker": ticker, "client_order_id": coid, "side": "bid", "count": format!("{count}.00"),
            "price": format!("{:.4}", order_yes_price_c(exit_no_c) as f64 / 100.0),
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": true, "reduce_only": false});
        self.call("POST", "/portfolio/events/orders", Some(&b))
    }
    /// check/diagnostic only: plain YES bid
    fn bid_yes(&self, ticker: &str, price_c: i64, count: i64, coid: &str) -> (u16, Value) {
        let b = json!({"ticker": ticker, "client_order_id": coid, "side": "bid", "count": format!("{count}.00"), "price": format!("{:.4}", price_c as f64 / 100.0),
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": true, "reduce_only": false});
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
struct Quote { ticker: String, bid_c: i64, ask_c: i64, bid_sz: f64, ask_sz: f64, src: &'static str }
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
                        bid_sz: f("yes_bid_size_fp"), ask_sz: f("yes_ask_size_fp"), src: "rest" });
        }
        cursor = d["cursor"].as_str().unwrap_or("").to_string();
        if cursor.is_empty() { break; }
    }
    Ok(out)
}

#[derive(Clone, Debug)]
struct PinLive { p_home: f64, rt: f64, pscore: Option<(i64, i64)> }
#[derive(Clone)]
struct Pin { live: HashMap<(String, String), PinLive>, pre: HashMap<(String, String), f64>, susp: std::collections::HashSet<(String, String)> }

fn read_pin(data: &Path) -> Pin {
    let mut best: Option<(SystemTime, Value)> = None;
    for p in ["ingest/run/board.json", "hz/run/board.json"] {
        let path = data.join(p);
        if let (Ok(md), Ok(s)) = (fs::metadata(&path), fs::read_to_string(&path)) {
            if let (Ok(m), Ok(v)) = (md.modified(), serde_json::from_str::<Value>(&s)) { if best.as_ref().map_or(true, |b| m > b.0) { best = Some((m, v)); } }
        }
    }
    let mut pin = Pin { live: HashMap::new(), pre: HashMap::new(), susp: std::collections::HashSet::new() };
    let Some((_, board)) = best else { return pin };
    for ev in board["events"].as_array().unwrap_or(&vec![]) {
        if ev["league_name"] != "NHL" { continue; }
        let (Some(h), Some(a)) = (team_code(ev["home"].as_str().unwrap_or("")), team_code(ev["away"].as_str().unwrap_or(""))) else { continue };
        let p0 = &ev["periods"]["num_0"];
        let ml = &p0["money_line"];
        let (Some(oh), Some(oa), true) = (ml["home"].as_f64(), ml["away"].as_f64(), p0["status"] == "open") else {
            // a LIVE game whose full-game market is closed or has no moneyline = Pinnacle has suspended it (goal, penalty, review, stoppage...)
            if ev["event_type"] == "live" { pin.susp.insert((h.to_string(), a.to_string())); }
            continue
        };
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
struct Tracker { id: String, game: String, team: String, ticker: String, t_pin: f64, src_first: String, delta: f64, base_mid: Option<f64>, is_dog: bool, eligible: String, div_pp: Option<f64>, postonly_c: Option<i64>, detect_ts: f64, traded: bool }

struct SuspTracker { id: String, game: String, onset: f64, base_home: Option<f64>, base_away: Option<f64>, home: String, away: String }

/// which side's mid moved by at least `thr` cents since the suspension began
fn susp_moved(base: (Option<f64>, Option<f64>), now: (Option<f64>, Option<f64>), thr: f64) -> Option<&'static str> {
    match (base.0, now.0) { (Some(b), Some(n)) if (n - b).abs() >= thr => return Some("home"), _ => {} }
    match (base.1, now.1) { (Some(b), Some(n)) if (n - b).abs() >= thr => Some("away"), _ => None }
}

struct Cfg { p: Params, demo: bool, latency_s: f64, exit_policy: &'static str }

struct Ctx {
    data: PathBuf, bot: PathBuf, cfg: Cfg, demo: Option<Demo>, agent: ureq::Agent, state: Value,
    games: Vec<Game>, last_espn: f64, espn_ok: Option<f64>, prev_scores: HashMap<String, (i64, i64)>,
    quotes: Quotes, last_kq: f64, kq_ok: Option<f64>,
    hist: HashMap<String, Vec<(f64, f64)>>, last_rt: HashMap<String, f64>, last_shock: HashMap<String, f64>,
    last_log: HashMap<String, f64>, last_orders: HashMap<String, f64>, last_trades: HashMap<String, f64>, need_reconcile: bool,
    pin_cache: Option<((SystemTime, u64, SystemTime, u64), Pin)>, drops_off: Option<u64>, sse_pscore: HashMap<(String, String), (i64, i64, f64)>,
    src_log: HashMap<String, Vec<(f64, f64, &'static str)>>, trackers: Vec<Tracker>, qhist: HashMap<String, Vec<(f64, i64, i64)>>,
    ws_rx: Option<std::sync::mpsc::Receiver<wsio::Out>>, ws_tx: Option<std::sync::mpsc::Sender<Vec<String>>>, ws_tickers: Vec<String>, ws_state: String,
    wtop: HashMap<String, (Quote, f64, f64)>, wchange: HashMap<String, f64>, rest_top: HashMap<String, (i64, i64)>, bench_lag_ms: Vec<f64>, drops_seen: u64, ev_day: String,
    susp_prev: HashMap<String, bool>, susp_trackers: Vec<SuspTracker>,
}

impl Ctx {
    fn journal(&mut self, kind: &str, mut row: Value) {
        row["ts"] = json!((now() * 1000.0).round() / 1000.0);
        row["kind"] = json!(kind);
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(self.bot.join("decisions.jsonl")) { let _ = writeln!(f, "{row}"); }
        println!("[fastpuck] {kind} {}", row.as_object().map(|o| o.iter().filter(|(k, _)| !["ts", "kind", "tape"].contains(&k.as_str())).map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join(" ")).unwrap_or_default());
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
    fn opp_quote(&self, g: &Game, dog: Side) -> Option<Quote> {
        let opp = if dog == Side::Home { &g.away } else { &g.home };
        self.quote_of(&g.key, opp)
    }
    /// best available quote for one team's market: a fresh WebSocket book beats the 1 Hz REST snapshot
    fn quote_of(&self, key: &str, code: &str) -> Option<Quote> {
        let q = self.quotes.get(key).and_then(|m| m.get(code)).cloned()?;
        if let Some((w, _, recv)) = self.wtop.get(&q.ticker) { if now() - recv <= WS_FRESH_S { return Some(w.clone()); } }
        Some(q)
    }
    /// replay input: typed event log (pin / kbook / ktrade / espn), local receipt clocks
    fn ev(&mut self, row: Value) {
        let day = Utc::now().format("%Y%m%d").to_string();
        let dir = self.bot.join("events");
        let _ = fs::create_dir_all(&dir);
        self.ev_day = day.clone();
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(dir.join(format!("{day}.jsonl"))) { let _ = writeln!(f, "{row}"); }
    }
    fn side_code<'a>(&self, g: &'a Game, s: Side) -> &'a str { if s == Side::Home { &g.home } else { &g.away } }
    fn stage(&mut self, key: &str, st: &str) {
        if self.state["games"][key]["stage"] != json!(st) { self.state["games"][key]["stage"] = json!(st); self.journal("STAGE", json!({"game": key, "stage": st})); }
    }
    fn g(&self, key: &str) -> &Value { &self.state["games"][key] }
}

fn qj(q: &Option<Quote>) -> Value { q.as_ref().map_or(Value::Null, |q| json!({"b": q.bid_c, "a": q.ask_c, "bs": q.bid_sz, "as": q.ask_sz, "src": q.src})) }
fn opp_of(q: &Option<Quote>) -> Option<Opp> { q.as_ref().map(|q| Opp { yes_bid_c: q.bid_c, yes_ask_c: q.ask_c }) }
fn fair_dog(p_home: f64, dog: Side) -> f64 { if dog == Side::Home { p_home } else { 1.0 - p_home } }
fn parse_iso(s: &str) -> Option<f64> { DateTime::parse_from_rfc3339(s).ok().map(|d| d.timestamp_millis() as f64 / 1000.0) }
fn f64_of(v: &Value) -> Option<f64> { v.as_str().and_then(|s| s.parse::<f64>().ok()).or(v.as_f64()) }

fn file_sig(p: &Path) -> (SystemTime, u64) { fs::metadata(p).map(|m| (m.modified().unwrap_or(UNIX_EPOCH), m.len())).unwrap_or((UNIX_EPOCH, 0)) }

fn pin_now(c: &mut Ctx) -> Pin {
    let a = file_sig(&c.data.join("ingest/run/board.json")); let b = file_sig(&c.data.join("hz/run/board.json"));
    let sig = (a.0, a.1, b.0, b.1);
    if let Some((s, p)) = &c.pin_cache { if *s == sig { return p.clone(); } }
    let p = read_pin(&c.data);
    c.pin_cache = Some((sig, p.clone()));
    p
}

/// insert a Pinnacle sample in receipt-time order (SSE and REST both feed the same series); remember which source showed it
fn insert_sample(c: &mut Ctx, key: &str, rt: f64, p_home: f64, src: &'static str) {
    let h = c.hist.entry(key.to_string()).or_default();
    if h.iter().any(|x| (x.0 - rt).abs() < 1e-6 && (x.1 - p_home).abs() < 1e-9) { return; }
    let pos = h.iter().rposition(|x| x.0 <= rt).map_or(0, |i| i + 1);
    h.insert(pos, (rt, p_home));
    while h.first().map_or(false, |x| rt - x.0 > 180.0) { h.remove(0); }
    let l = c.src_log.entry(key.to_string()).or_default();
    l.push((rt, p_home, src));
    while l.first().map_or(false, |x| rt - x.0 > 180.0) { l.remove(0); }
    c.ev(json!({"src": "pin", "feed": src, "key": key, "p_home": p_home, "rt": rt}));
}

/// One SSE moneyline drop -> (home code, away code, de-vigged P(home) from the two current prices, our receipt time, price_x, price_y). price_x is the dropped outcome's NEW price.
fn parse_drop(d: &Value) -> Option<(&'static str, &'static str, f64, f64, f64, f64)> {
    if d["league"] != "NHL" { return None; }
    let (h, a) = (team_code(d["home"].as_str()?)?, team_code(d["away"].as_str()?)?);
    let (px, py) = (d["price_x"].as_f64()?, d["price_y"].as_f64()?);
    let po = devig_power(px, py)?;
    let p_home = match d["outcome"].as_str()? { "Home" => po, "Away" => 1.0 - po, _ => return None };
    Some((h, a, p_home, d["recv"].as_f64().unwrap_or_else(now), px, py))
}

/// Tail run/drops.jsonl (SSE moneyline drops written by the ingestor at receipt). Starts at the END of the file: history is never replayed into live decisions.
fn poll_drops(c: &mut Ctx) {
    let path = c.data.join("ingest/run/drops.jsonl");
    let Ok(md) = fs::metadata(&path) else { return };
    let len = md.len();
    let off = match c.drops_off { Some(o) if o <= len => o, Some(_) => 0, None => { c.drops_off = Some(len); return } };
    if len == off { return; }
    let Ok(mut f) = fs::File::open(&path) else { return };
    use std::io::{Read, Seek, SeekFrom};
    if f.seek(SeekFrom::Start(off)).is_err() { return; }
    let mut buf = String::new();
    if f.take(len - off).read_to_string(&mut buf).is_err() { return; }
    let upto = buf.rfind('\n').map_or(0, |i| i + 1);                 // only complete lines
    c.drops_off = Some(off + upto as u64);
    for line in buf[..upto].lines() {
        let Ok(d) = serde_json::from_str::<Value>(line) else { continue };
        let Some((h, a, p_home, rt, px, py)) = parse_drop(&d) else { continue };
        c.drops_seen += 1;
        if let (Some(hs), Some(as_)) = (d["home_score"].as_i64(), d["away_score"].as_i64()) { c.sse_pscore.insert((h.to_string(), a.to_string()), (hs, as_, rt)); }
        let key = c.games.iter().find(|g| g.home == h && g.away == a).map(|g| g.key.clone());
        let Some(key) = key else { continue };
        c.ev(json!({"src": "sse_raw", "key": key, "outcome": d["outcome"], "from": d["from_price"], "to": d["to_price"], "px": px, "py": py, "nvp": d["nvp"], "alerted_ms": d["alerted_ms"],
            "dispatched_ms": d["dispatched_ms"], "flushed_ms": d["flushed_ms"], "recv": rt, "mono": d["mono"], "score": [d["home_score"].clone(), d["away_score"].clone()]}));
        if c.games.iter().any(|g| g.key == key && g.state == "in") { insert_sample(c, &key, rt, p_home, "sse"); }
    }
}

/// consume WebSocket frames (if the observation socket is enabled): keep the freshest top of book per ticker
fn poll_ws(c: &mut Ctx) {
    let Some(rx) = c.ws_rx.as_ref() else { return };
    let outs: Vec<wsio::Out> = rx.try_iter().collect();
    for o in outs {
        match o {
            wsio::Out::Conn(s) => {
                c.ws_state = s.clone();
                if s.contains("disconnect") || s.contains("closed") || s.contains("silent") { c.wtop.clear(); }     // stale books are never served
                c.journal("WS_CONN", json!({"state": s}));
            }
            wsio::Out::Ws { ev, recv, .. } => match ev {
                ws::WsEvent::Top { ticker, top, seq, exch_ts, snapshot } => {
                    c.wchange.insert(ticker.clone(), recv);
                    match top.and_then(|t| t.cents().map(|(b, a)| (t, b, a))) {
                        Some((t, b, a)) => {
                            c.wtop.insert(ticker.clone(), (Quote { ticker: ticker.clone(), bid_c: b, ask_c: a, bid_sz: t.yes_bid_qty_h as f64 / 100.0, ask_sz: t.yes_ask_qty_h as f64 / 100.0, src: "ws" }, seq as f64, recv));
                            c.ev(json!({"src": "kbook", "feed": "ws", "ticker": ticker, "bid_c": b, "ask_c": a, "bq": t.yes_bid_qty_h, "aq": t.yes_ask_qty_h, "seq": seq, "exch_ts": exch_ts, "recv": recv, "snapshot": snapshot}));
                        }
                        None => { c.wtop.remove(&ticker); }
                    }
                }
                ws::WsEvent::Trade { ticker, yes_price_e4, count_h, taker_side, exch_ts } => c.ev(json!({"src": "ktrade", "ticker": ticker, "yes_e4": yes_price_e4, "count_h": count_h, "taker": taker_side, "exch_ts": exch_ts, "recv": recv})),
                ws::WsEvent::Gap { sid, expected, got } => c.journal("WS_GAP", json!({"sid": sid, "expected": expected, "got": got, "action": "get_snapshot sent"})),
                ws::WsEvent::Corrupt { ticker, why } => c.journal("WS_CORRUPT", json!({"ticker": ticker, "why": why})),
                ws::WsEvent::Error(e) => c.journal("WS_ERROR", json!({"err": e})),
                ws::WsEvent::Subscribed { .. } | ws::WsEvent::Delta { .. } => {}
            },
        }
    }
    // keep the socket subscribed to every market of today's games
    if let Some(tx) = c.ws_tx.as_ref() {
        let mut want: Vec<String> = c.games.iter().filter(|g| g.state != "post").flat_map(|g| c.quotes.get(&g.key).map(|m| m.values().map(|q| q.ticker.clone()).collect::<Vec<_>>()).unwrap_or_default()).collect();
        want.sort(); want.dedup();
        if want != c.ws_tickers && !want.is_empty() { let _ = tx.send(want.clone()); c.ws_tickers = want; }
    }
}

/// REST vs WebSocket: when REST first shows a top-of-book change for a ticker, how long ago did the WebSocket show it? (ms; positive = WebSocket was earlier)
fn bench_rest_vs_ws(c: &mut Ctx, t_rest: f64) {
    let snapshot: Vec<Quote> = c.quotes.values().flat_map(|m| m.values().cloned()).collect();
    for q in snapshot {
        let cur = (q.bid_c, q.ask_c);
        if let Some(prev) = c.rest_top.insert(q.ticker.clone(), cur) {
            if prev != cur {
                c.ev(json!({"src": "kbook", "feed": "rest", "ticker": q.ticker, "bid_c": q.bid_c, "ask_c": q.ask_c, "bq": (q.bid_sz * 100.0) as i64, "aq": (q.ask_sz * 100.0) as i64, "recv": t_rest}));
                if let Some(w) = c.wchange.get(&q.ticker).copied() { if t_rest - w >= 0.0 && t_rest - w < 5.0 { c.bench_lag_ms.push((t_rest - w) * 1000.0); } }
            }
        }
    }
    let n = c.bench_lag_ms.len(); if n > 500 { c.bench_lag_ms.drain(..n - 500); }
}

/// first time each source showed the move: (sse_first, rest_first) receipt times of a sample at/after the shock's base level
fn first_by_source(log: &[(f64, f64, &'static str)], side: Side, base_t: f64, thr: f64) -> (Option<f64>, Option<f64>) {
    let f = |p: f64| if side == Side::Home { p } else { 1.0 - p };
    let base = log.iter().filter(|x| x.0 <= base_t + 1e-9).map(|x| f(x.1)).fold(f64::MAX, f64::min);
    let first = |src: &str| log.iter().filter(|x| x.2 == src && x.0 >= base_t - 1e-9 && f(x.1) - base >= thr - 1e-9).map(|x| x.0).fold(None, |a: Option<f64>, t| Some(a.map_or(t, |v| v.min(t))));
    (first("sse"), first("rest"))
}

/// resolve shock trackers: when did the shocked team's own Kalshi market first reprice (>= 3c)? Measured on OUR receipt clock (WS frame or REST fetch).
fn track_shocks(c: &mut Ctx) {
    let t = now();
    let mut done = vec![];
    for (i, tr) in c.trackers.iter().enumerate() {
        let q = c.games.iter().find(|g| g.key == tr.game).and_then(|g| c.quote_of(&g.key, &tr.team));
        let recv = q.as_ref().map(|q| if q.src == "ws" { c.wtop.get(&q.ticker).map_or(t, |x| x.2) } else { c.kq_ok.unwrap_or(t) }).unwrap_or(t);
        let mid = q.as_ref().filter(|q| q.bid_c > 0 && q.ask_c > q.bid_c).map(|q| (q.bid_c + q.ask_c) as f64 / 2.0);
        let moved = matches!((mid, tr.base_mid), (Some(m), Some(b)) if (m - b).abs() >= 3.0);
        if moved || t - tr.detect_ts > 120.0 { done.push((i, moved, recv, mid, q.map(|q| q.src))); }
    }
    for (i, moved, recv, mid, src) in done.into_iter().rev() {
        let tr = c.trackers.remove(i);
        let kal_ms = if moved { Some((recv - tr.t_pin) * 1000.0) } else { None };
        c.journal("SHOCK_RESOLVED", json!({"id": tr.id, "game": tr.game, "team": tr.team, "is_underdog": tr.is_dog, "delta_pp": tr.delta * 100.0, "pin_first_src": tr.src_first,
            "t_pin_rt": tr.t_pin, "detect_lag_ms": (tr.detect_ts - tr.t_pin) * 1000.0, "kalshi_moved": moved, "kalshi_first_reprice_recv": if moved { Some(recv) } else { None },
            "kalshi_minus_pin_ms": kal_ms, "pin_first": kal_ms.map(|m| m >= 0.0), "quote_src": src, "base_mid": tr.base_mid, "mid_at_resolve": mid, "eligible": tr.eligible,
            "div_pp_at_detect": tr.div_pp, "postonly_policy_c_cents": tr.postonly_c, "traded": tr.traded, "resolution": "tape-clock; REST quotes are 1 s granular, WebSocket frames are not"}));
    }
}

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

// ---------------------------------------------------------------- demo order mechanics (only when demo orders are enabled)
fn refresh_order(c: &mut Ctx, key: &str, force: bool) {
    let t = now();
    if !force && c.last_orders.get(key).map_or(false, |l| t - l < 5.0) { return; }
    c.last_orders.insert(key.into(), t);
    let Some(oid) = c.g(key)["order_id"].as_str().map(String::from) else { return };
    let Some(demo) = c.demo.as_ref() else { return };
    let (code, resp) = demo.order(&oid);
    if code != 200 { return; }
    let o = &resp["order"];
    let fill = f64_of(&o["fill_count_fp"]).unwrap_or(0.0);
    let old = c.g(key)["fill"].as_f64().unwrap_or(0.0);
    c.state["games"][key]["status"] = json!(o["status"].as_str().unwrap_or(""));
    c.state["games"][key]["fill"] = json!(fill);
    if fill > old {
        c.journal("FILL_DEMO", json!({"game": key, "fill": fill, "count": c.g(key)["count"], "note": "demo fill = API mechanics only, not evidence"}));
        post_demo_exit(c, key, fill - old);
    }
}

fn post_demo_exit(c: &mut Ctx, key: &str, qty: f64) {
    let (Some(bid), Some(fair)) = (c.g(key)["bid_c"].as_i64(), c.g(key)["fair_no"].as_f64()) else { return };
    let fair_now = c.g(key)["fair_now"].as_f64().unwrap_or(fair);
    let pol = EXIT_POLICIES.iter().find(|p| p.name == c.cfg.exit_policy).unwrap_or(&EXIT_POLICIES[1]);
    let Some(exit_c) = exit_target_c(pol, bid, fair_now) else { c.journal("EXIT_SKIPPED", json!({"game": key, "policy": pol.name, "why": "no room: hold to settlement"})); return };
    let ticker = c.g(key)["ticker"].as_str().unwrap_or("").to_string();
    let n = qty.floor() as i64;
    if n < 1 { return; }
    let Some(demo) = c.demo.as_ref() else { return };
    let (code, resp) = demo.sell_no_passive(&ticker, exit_c, n, &format!("nhl-gx-{}-{}", (now() * 1000.0) as u64, exit_c));
    let rec = json!({"policy": pol.name, "exit_no_c": exit_c, "count": n, "http": code, "order_id": resp["order_id"], "resp": if code == 200 || code == 201 { Value::Null } else { resp.clone() }, "ts": now()});
    if let Some(a) = c.state["games"][key]["exits"].as_array_mut() { a.push(rec.clone()); } else { c.state["games"][key]["exits"] = json!([rec.clone()]); }
    c.journal("EXIT_POSTED", json!({"game": key, "policy": pol.name, "exit_no_c": exit_c, "count": n, "http": code, "order_id": resp["order_id"], "resp": rec["resp"]}));
    c.stage(key, "PASSIVE_EXIT");
}

fn cancel_order(c: &mut Ctx, key: &str, reason: &str) {
    let mut call = None;
    if let (Some(oid), Some(demo)) = (c.g(key)["order_id"].as_str().map(String::from), c.demo.as_ref()) {
        let st = c.g(key)["status"].as_str().unwrap_or("").to_string();
        if !matches!(st.as_str(), "canceled" | "executed") { call = Some(demo.cancel(&oid).0); }
    }
    c.state["games"][key]["cancelled"] = json!({"reason": reason, "ts": now(), "http": call});
    c.state["games"][key]["closed"] = json!(true);
    c.journal("CANCEL", json!({"game": key, "reason": reason, "http": call, "shadow": c.demo.is_none()}));
    refresh_order(c, key, true);
    let filled = c.g(key)["fill"].as_f64().unwrap_or(0.0) > 0.0 || c.g(key)["sim_qty"].as_f64().unwrap_or(0.0) > 0.0;
    c.stage(key, if filled { "POSITION_OPEN" } else { "CANCELED" });
}

/// Reconcile exchange (demo) resting orders with persisted state: adopt acknowledged-late orders, cancel (with a journal row) orphans of our own prefix.
fn reconcile(c: &mut Ctx) {
    c.need_reconcile = false;
    let Some(demo) = c.demo.as_ref() else { return };
    let (code, resp) = demo.call("GET", "/portfolio/orders?status=resting&limit=200", None);
    if code != 200 { c.journal("RECONCILE_ERROR", json!({"http": code})); return; }
    let orders = resp["orders"].as_array().cloned().unwrap_or_default();
    let known: Vec<String> = c.state["games"].as_object().map(|o| o.values().flat_map(|g| {
        let mut v = vec![g["order_id"].as_str().unwrap_or("").to_string()];
        if let Some(ex) = g["exits"].as_array() { v.extend(ex.iter().map(|x| x["order_id"].as_str().unwrap_or("").to_string())); }
        v }).collect()).unwrap_or_default();
    let (mut adopt, mut orphans) = (vec![], vec![]);
    for o in &orders {
        let (oid, coid) = (o["order_id"].as_str().unwrap_or(""), o["client_order_id"].as_str().unwrap_or(""));
        if !coid.starts_with("nhl-g") || known.iter().any(|k| k == oid) { continue; }
        let hit = c.state["games"].as_object().and_then(|m| m.iter().find(|(_, g)| g["client_order_id"] == json!(coid)).map(|(k, _)| k.clone()));
        match hit {
            Some(k) => adopt.push((k, oid.to_string())),
            None => { let r = demo.cancel(oid); orphans.push(json!({"order_id": oid, "client_order_id": coid, "ticker": o["ticker"], "http": r.0})); }
        }
    }
    let mut adopted = vec![];
    for (k, oid) in adopt { c.state["games"][&k]["order_id"] = json!(oid); c.state["games"][&k]["status"] = json!("resting"); adopted.push(k); }
    for o in orphans { c.journal("ORPHAN_ORDER_CANCELLED", o); }
    c.journal("RECONCILE", json!({"resting": orders.len(), "adopted": adopted}));
}

// ---------------------------------------------------------------- shadow fills / exits from PRODUCTION public prints (optimistic: queue ignored)
fn poll_sim(c: &mut Ctx, key: &str, force: bool) {
    let t = now();
    if !force && c.last_trades.get(key).map_or(false, |l| t - l < 3.0) { return; }
    c.last_trades.insert(key.into(), t);
    let g = c.g(key).clone();
    let (Some(ticker), Some(eff), Some(bid), Some(count)) = (g["ticker"].as_str().map(String::from), g["eff_post_ts"].as_f64(), g["bid_c"].as_i64(), g["count"].as_i64()) else { return };
    let fair = g["fair_no"].as_f64().unwrap_or(0.0);
    let cancelled_ts = g["cancelled"]["ts"].as_f64();
    let Ok(d) = http_get(&c.agent, &format!("{PROD_PUBLIC}/markets/trades?ticker={ticker}&min_ts={}&limit=500", eff.floor() as i64)) else { return };
    let trades: Vec<(i64, f64, f64, String)> = d["trades"].as_array().unwrap_or(&vec![]).iter().map(|tr| (
        f64_of(&tr["yes_price_dollars"]).map(|x| (x * 100.0).round() as i64).unwrap_or(0), parse_iso(tr["created_time"].as_str().unwrap_or("")).unwrap_or(0.0),
        f64_of(&tr["count_fp"]).unwrap_or(0.0), tr["taker_side"].as_str().unwrap_or("").to_string())).collect();
    // entry: our resting NO bid is a YES ask at ycut; a taker BUYING YES at >= ycut would have hit it, only while the order was alive
    let ycut = order_yes_price_c(bid);
    let (mut qty, mut first) = (0.0, f64::MAX);
    for (yp, ts, n, side) in &trades {
        if side == "yes" && *yp >= ycut && *ts >= eff && cancelled_ts.map_or(true, |ct| *ts <= ct) { qty += n; first = first.min(*ts); }
    }
    let qty = qty.min(count as f64);
    let old = g["sim_qty"].as_f64().unwrap_or(0.0);
    if qty > old {
        c.state["games"][key]["sim_qty"] = json!(qty);
        if old == 0.0 { c.state["games"][key]["sim_first_ts"] = json!(first); }
        c.journal("SIM_FILL_PRINT", json!({"game": key, "qty": qty, "of": count, "first_after_post_s": first - eff, "note": "optimistic: queue position ignored"}));
        c.stage(key, if qty < count as f64 { "PARTIAL" } else { "POSITION_OPEN" });
    }
    // exits: every research policy is simulated in parallel; a taker SELLING YES (buying NO) at <= our exit YES price would have hit our resting exit bid
    let sf = c.g(key)["sim_first_ts"].as_f64();
    let sq = c.g(key)["sim_qty"].as_f64().unwrap_or(0.0);
    if let (Some(sf), true) = (sf, sq > 0.0) {
        for pol in EXIT_POLICIES.iter() {
            let Some(exit_c) = exit_target_c(pol, bid, fair) else { continue };
            let yx = order_yes_price_c(exit_c);
            let (mut xq, mut xf) = (0.0, f64::MAX);
            for (yp, ts, n, side) in &trades { if side == "no" && *yp <= yx && *ts > sf + c.cfg.latency_s { xq += n; xf = xf.min(*ts); } }
            let xq = xq.min(sq);
            let oldx = c.g(key)["sim_exits"][pol.name]["qty"].as_f64().unwrap_or(0.0);
            if xq > oldx {
                c.state["games"][key]["sim_exits"][pol.name] = json!({"exit_no_c": exit_c, "qty": xq, "first_ts": xf});
                c.journal("SIM_EXIT_PRINT", json!({"game": key, "policy": pol.name, "exit_no_c": exit_c, "qty": xq, "entry_no_c": bid, "gross_c": exit_c - bid, "note": "optimistic: queue ignored; fees applied in LEDGER"}));
                c.stage(key, "PASSIVE_EXIT");
            }
        }
    }
}

/// Final ledger: one row per entered game, net of maker fees on both legs, per exit policy plus hold-to-settlement.
fn ledger(c: &mut Ctx, key: &str, g: &Game) {
    poll_sim(c, key, true);
    let st = c.g(key).clone();
    let (Some(bid), Some(count)) = (st["bid_c"].as_i64(), st["count"].as_i64()) else { return };
    let dog_home = st["dog_home"] == json!(true);
    let dog_won = if dog_home { g.hs > g.as_ } else { g.as_ > g.hs };
    let qty = st["sim_qty"].as_f64().unwrap_or(0.0).floor() as i64;
    let mut pols = json!({});
    for pol in EXIT_POLICIES.iter() {
        let x = &st["sim_exits"][pol.name];
        let ex = x["exit_no_c"].as_i64().map(|ec| (ec, x["qty"].as_f64().unwrap_or(0.0).floor() as i64)).filter(|(_, q)| *q > 0);
        pols[pol.name] = json!({"net_pnl_c": net_pnl_c(bid, qty, ex, dog_won), "exit": x});
    }
    let row = json!({"game": key, "underdog": st["underdog"], "underdog_won": dog_won, "final": [g.hs, g.as_], "entry_no_c": bid, "ordered": count, "sim_filled": qty,
        "hold_net_pnl_c": net_pnl_c(bid, qty, None, dog_won), "policies": pols, "cancel": st["cancelled"], "demo_fill": st["fill"], "markouts": st["markouts"],
        "fair_no_at_signal": st["fair_no"], "note": "simulated on production prints, queue ignored, assumed maker fees; demo fills are not evidence"});
    if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(c.bot.join("ledger.jsonl")) { let _ = writeln!(f, "{row}"); }
    c.journal("LEDGER", row);
    c.state["games"][key]["ledger_done"] = json!(now());
    c.stage(key, "SETTLED_CLOSED");
}

// ---------------------------------------------------------------- tick
fn tick(c: &mut Ctx) -> Result<(), String> {
    let t = now();
    if t - c.last_espn >= ESPN_EVERY_S {
        c.last_espn = t;
        match espn_games(&c.agent) {
            Ok(games) => {
                c.espn_ok = Some(t);
                let pin = read_pin(&c.data);
                for g in &games {
                    if let Some(prev) = c.prev_scores.get(&g.key).copied() {
                        if prev != (g.hs, g.as_) && g.state == "in" {
                            let pp = pin.live.get(&(g.home.clone(), g.away.clone())).map(|p| (p.p_home, t - p.rt));
                            score_change(c, g, prev, pp);
                        }
                    }
                    c.prev_scores.insert(g.key.clone(), (g.hs, g.as_));
                    if g.state != "pre" { c.ev(json!({"src": "espn", "key": g.key, "home": g.home, "away": g.away, "state": g.state, "hs": g.hs, "as": g.as_, "period": g.period, "clk": g.remaining, "recv": t})); }
                }
                c.games = games;
            }
            Err(e) => { if c.throttled("espn_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "espn"})); } }
        }
    }
    let espn_age = c.espn_ok.map(|x| t - x);
    poll_drops(c);
    poll_ws(c);
    let pin = pin_now(c);
    let rest_every = if c.ws_rx.is_some() && c.ws_state == "connected" { 5.0 } else { KALSHI_EVERY_S };
    if t - c.last_kq >= rest_every {
        c.last_kq = t;
        match kalshi_quotes(&c.agent) {
            Ok(q) => { c.quotes = q; c.kq_ok = Some(t); bench_rest_vs_ws(c, t); }
            Err(e) => { if c.throttled("k_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "kalshi"})); } }
        }
        let games = c.games.clone();
        for g in games.iter() { for code in [&g.home, &g.away] { if let Some(q) = c.quote_of(&g.key, code) { let h = c.qhist.entry(q.ticker.clone()).or_default(); h.push((t, q.bid_c, q.ask_c)); while h.first().map_or(false, |x| t - x.0 > 300.0) { h.remove(0); } } } }
        for g in games.iter().filter(|g| g.state == "in") {
            let lv = pin.live.get(&(g.home.clone(), g.away.clone()));
            let qq = |code: &str| qj(&c.quote_of(&g.key, code));
            let row = json!({"t": t, "ev": g.key, "st": g.state, "p": g.period, "clk": g.remaining, "hs": g.hs, "as": g.as_, "espn_age": espn_age,
                "pre": c.state["pre"][&g.key]["p_home"], "pin": lv.map(|p| json!({"p_home": p.p_home, "rt": p.rt, "age": t - p.rt, "ps": p.pscore})),
                "k": {"home": qq(&g.home), "away": qq(&g.away)}});
            c.tape(&row);
        }
    }
    if c.need_reconcile { reconcile(c); }
    let kalshi_age = c.kq_ok.map(|x| t - x);
    let games = c.games.clone();
    let mut rows = vec![];
    for g in &games {
        let pk = (g.home.clone(), g.away.clone());
        if g.state == "pre" || c.state["pre"].get(&g.key).is_none() {
            if let Some(p) = pin.pre.get(&pk) {
                let changed = c.state["pre"][&g.key]["p_home"].as_f64().map_or(true, |x| (x - p).abs() > 1e-9);
                c.state["pre"][&g.key] = json!({"p_home": p, "ts": t});
                if changed { c.ev(json!({"src": "pre", "key": g.key, "home": g.home, "away": g.away, "p_home": p, "recv": t})); }
            }
        }
        let pre = c.state["pre"][&g.key]["p_home"].as_f64();
        let live = pin.live.get(&pk).cloned();
        if g.state == "in" {
            if let Some(l) = &live {
                if c.last_rt.get(&g.key).map_or(true, |r| l.rt > *r) {
                    c.last_rt.insert(g.key.clone(), l.rt);
                    insert_sample(c, &g.key, l.rt, l.p_home, "rest");
                }
            }
        }
        let pin_age = live.as_ref().map(|l| t - l.rt);
        if g.state == "in" {
            let s_now = pin.susp.contains(&pk);
            let was = c.susp_prev.get(&g.key).copied().unwrap_or(false);
            if s_now != was {
                c.susp_prev.insert(g.key.clone(), s_now);
                let (qh, qa) = (c.quote_of(&g.key, &g.home), c.quote_of(&g.key, &g.away));
                let mid_of = |q: &Option<Quote>| q.as_ref().filter(|q| q.bid_c > 0 && q.ask_c > q.bid_c).map(|q| (q.bid_c + q.ask_c) as f64 / 2.0);
                c.ev(json!({"src": "psusp", "key": g.key, "suspended": s_now, "recv": t}));
                if s_now {
                    c.journal("SUSPEND_ONSET", json!({"game": g.key, "espn_score": [g.hs, g.as_], "period": g.period, "remaining_s": g.remaining, "espn_age_s": espn_age, "quote_home": qj(&qh), "quote_away": qj(&qa), "pin_score": live.as_ref().and_then(|l| l.pscore)}));
                    c.susp_trackers.push(SuspTracker { id: format!("{}-{}", g.key, (t * 1000.0) as u64), game: g.key.clone(), onset: t, base_home: mid_of(&qh), base_away: mid_of(&qa), home: g.home.clone(), away: g.away.clone() });
                } else {
                    c.journal("SUSPEND_REOPEN", json!({"game": g.key, "espn_score": [g.hs, g.as_], "pin_fair_home_after": live.as_ref().map(|l| l.p_home)}));
                }
            }
        }
        let dog = pre.and_then(underdog);
        let entered = c.state["games"].get(&g.key).is_some();
        let mut reason = if g.state != "in" { format!("GAME_{}", g.state.to_uppercase()) } else { "WATCHING".to_string() };
        let mut shock_dbg = Value::Null;
        let mut stage_now = if entered { c.g(&g.key)["stage"].as_str().unwrap_or("").to_string() } else { "WATCHING".to_string() };

        // ---- Pinnacle shocks: journal every one (both sides, >= 3pp); trade only the underdog side above the configured threshold
        if g.state == "in" {
            let hist = c.hist.get(&g.key).cloned().unwrap_or_default();
            for side in [Side::Home, Side::Away] {
                let Some(sh) = shock(&hist, side, SHOCK_LOG_PP) else { continue };
                shock_dbg = json!({"side": c.side_code(g, side), "delta_pp": (sh.delta * 1000.0).round() / 10.0, "dt_s": sh.dt_s});
                if !entered { stage_now = "PINNACLE_SHOCK".into(); }
                let is_dog = dog == Some(side);
                let trade_shock = sh.delta >= c.cfg.p.shock_pp - 1e-9;
                let inputs = Inputs { period: g.period, remaining_s: g.remaining, pre_p_home: pre, hs: g.hs, as_: g.as_, shock_side: if trade_shock { Some(side) } else { None }, shock_delta: Some(sh.delta), espn_age_s: espn_age,
                    pin_score_lead: pin_score_lead(c, g, dog, &live),
                    fair_underdog: live.as_ref().map(|l| fair_dog(l.p_home, dog.unwrap_or(side))), pin_age_s: pin_age, opp: dog.and_then(|d| opp_of(&c.opp_quote(g, d))) };
                let ev = evaluate(&inputs, &c.cfg.p);
                let kkey = format!("{}:{}", g.key, c.side_code(g, side));
                if c.last_shock.get(&kkey).map_or(true, |l| t - l >= SHOCK_COOLDOWN_S) {
                    c.last_shock.insert(kkey.clone(), t);
                    let (sse_first, rest_first) = first_by_source(&c.src_log.get(&g.key).cloned().unwrap_or_default(), side, t - sh.dt_s - 1e-3 - 0.0, SHOCK_LOG_PP);
                    let t_pin = [sse_first, rest_first].iter().flatten().cloned().fold(f64::MAX, f64::min);
                    let t_pin = if t_pin == f64::MAX { live.as_ref().map_or(t, |l| l.rt) } else { t_pin };
                    let team_code_ = c.side_code(g, side).to_string();
                    let tq = c.quote_of(&g.key, &team_code_);
                    let ticker_ = tq.as_ref().map(|q| q.ticker.clone()).unwrap_or_default();
                    let base_mid = c.qhist.get(&ticker_).and_then(|h| h.iter().rev().find(|x| x.0 <= t_pin).map(|x| (x.1 + x.2) as f64 / 2.0)).or(tq.as_ref().filter(|q| q.bid_c > 0 && q.ask_c > q.bid_c).map(|q| (q.bid_c + q.ask_c) as f64 / 2.0));
                    c.trackers.push(Tracker { id: format!("{}-{}-{}", g.key, team_code_, (t * 1000.0) as u64), game: g.key.clone(), team: team_code_, ticker: ticker_, t_pin,
                        src_first: match (sse_first, rest_first) { (Some(a), Some(b)) => if a <= b { "sse".into() } else { "rest".into() }, (Some(_), None) => "sse".into(), (None, Some(_)) => "rest".into(), _ => "unknown".into() },
                        delta: sh.delta, base_mid, is_dog, eligible: ev.reason.clone(), div_pp: ev.div.map(|d| d * 100.0), postonly_c: ev.quotes.and_then(|q| q.c_cap), detect_ts: t, traded: false });
                    c.journal("FEED_COMPARE", json!({"game": g.key, "side": c.side_code(g, side), "sse_first_rt": sse_first, "rest_first_rt": rest_first, "sse_minus_rest_ms": match (sse_first, rest_first) { (Some(a), Some(b)) => Some((a - b) * 1000.0), _ => None }}));
                    let tape = json!({"hist": hist.iter().rev().take(12).collect::<Vec<_>>()});
                    c.journal("PIN_SHOCK", json!({"game": g.key, "side": c.side_code(g, side), "is_underdog": is_dog, "from": sh.from, "to": sh.to, "delta_pp": sh.delta * 100.0,
                        "ge3": sh.delta >= 0.03 - 1e-9, "ge5": sh.delta >= 0.05 - 1e-9, "ge7": sh.delta >= 0.07 - 1e-9, "dt_s": sh.dt_s,
                        "pin_rt": live.as_ref().map(|l| l.rt), "pin_age_s": pin_age, "pin_score": live.as_ref().and_then(|l| l.pscore), "espn_score": [g.hs, g.as_],
                        "period": g.period, "remaining_s": g.remaining, "espn_age_s": espn_age, "eligible": ev.reason, "traded_threshold": c.cfg.p.shock_pp,
                        "opp_quote": qj(&dog.and_then(|d| c.opp_quote(g, d))), "tape": tape}));
                }
                if !is_dog || entered || !trade_shock { continue; }
                reason = ev.reason.clone();
                if !ev.ok { continue; }
                stage_now = "DIVERGENCE_CONFIRMED".into();
                // confirm on a FRESH production book (kill switch: if the fetch fails we do nothing)
                if c.opp_quote(g, dog.unwrap()).map_or(true, |q| q.src != "ws") { match kalshi_quotes(&c.agent) { Ok(q) => { c.quotes = q; c.kq_ok = Some(now()); } Err(_) => continue } }   // a fresh WebSocket book needs no REST re-fetch
                let d = dog.unwrap();
                let opp_q = c.opp_quote(g, d);
                let inputs2 = Inputs { opp: opp_of(&opp_q), pin_age_s: live.as_ref().map(|l| now() - l.rt), ..inputs.clone() };
                if let Some(tr) = c.trackers.iter_mut().rev().find(|x| x.game == g.key) { tr.traded = true; }
                let ev2 = evaluate(&inputs2, &c.cfg.p);
                if !ev2.ok {
                    reason = format!("FRESH_{}", ev2.reason);
                    if c.throttled(&format!("{}:missed", g.key), 10.0) {
                        c.journal("MISSED", json!({"game": g.key, "reason": ev2.reason, "first": ev.reason, "fair_no": ev2.fair_no, "div": ev2.div, "max_bid_c": ev2.max_bid_c,
                            "quotes": ev2.quotes.map(|q| json!({"A": q.a_join, "B": q.b_improve, "C": q.c_cap})), "opp_quote": qj(&opp_q)}));
                    }
                    continue;
                }
                let bid = ev2.bid_c.unwrap();
                let oq = opp_q.clone().unwrap();
                let qc = ev2.quotes.unwrap();
                let plan = json!({"ticker": oq.ticker, "underdog": c.side_code(g, d), "opponent": c.side_code(g, d.other()), "policy": c.cfg.p.policy.to_string(),
                    "no_bid_c": bid, "yes_price_c": order_yes_price_c(bid), "count": ev2.count, "fair_no": ev2.fair_no, "max_bid_c": ev2.max_bid_c,
                    "quotes": {"A_join": qc.a_join, "B_improve": qc.b_improve, "C_cap": qc.c_cap}, "gross_c": ev2.gross_c, "net_est_c": ev2.net_c, "div_pp": ev2.div.map(|x| x * 100.0),
                    "book": {"opp_yes_bid": oq.bid_c, "opp_yes_ask": oq.ask_c, "no_bid": 100 - oq.ask_c, "no_ask": 100 - oq.bid_c, "bid_sz": oq.bid_sz, "ask_sz": oq.ask_sz},
                    "shock": shock_dbg, "pin_age_s": inputs2.pin_age_s, "signal_ts": t, "usd": c.cfg.p.usd, "demo_orders": c.demo.is_some(),
                    "params": {"shock_pp": c.cfg.p.shock_pp, "min_div": c.cfg.p.min_div, "net_edge_c": c.cfg.p.net_edge_c, "buffer_c": c.cfg.p.buffer_c, "maker_rate": c.cfg.p.maker_rate}});
                if Path::new(&c.data.join("DISARM")).exists() {
                    if c.throttled(&format!("{}:DISARM", g.key), 30.0) { c.journal("SKIP", json!({"game": g.key, "reason": "DISARM", "plan": plan})); }
                    continue;
                }
                let tsend = now();
                c.state["games"][&g.key] = json!({"ticker": oq.ticker, "underdog": c.side_code(g, d), "opponent": c.side_code(g, d.other()), "dog_home": d == Side::Home,
                    "posted_ts": tsend, "eff_post_ts": tsend + c.cfg.latency_s, "signal_ts": t, "bid_c": bid, "count": ev2.count, "fair_no": ev2.fair_no, "lead_at_post": lead(d, g.hs, g.as_),
                    "confirmed_ts": null, "markouts": [], "closed": false, "status": "pending", "fill": 0.0, "stage": "POST_ONLY_ENTRY", "shadow": c.demo.is_none()});
                c.save();
                if c.demo.is_none() {
                    c.journal("SHADOW_BUY_NO", plan);
                    c.state["games"][&g.key]["status"] = json!("shadow_resting");
                    c.stage(&g.key, "WAITING_FOR_FILL");
                    continue;
                }
                c.journal("BUY_NO", plan);
                let coid = format!("nhl-gs-{}-{}", (tsend * 1000.0) as u64, bid);
                c.state["games"][&g.key]["client_order_id"] = json!(coid);
                let (code, resp) = c.demo.as_ref().unwrap().buy_no(&oq.ticker, bid, ev2.count, &coid);
                let tack = now();
                c.state["games"][&g.key]["send_ts"] = json!(tsend);
                c.state["games"][&g.key]["ack_ts"] = json!(tack);
                c.state["games"][&g.key]["http"] = json!(code);
                if (code == 200 || code == 201) && resp["order_id"].is_string() {
                    c.state["games"][&g.key]["order_id"] = resp["order_id"].clone();
                    c.state["games"][&g.key]["status"] = json!("resting");
                    c.stage(&g.key, "WAITING_FOR_FILL");
                } else if code == 0 || code >= 500 {
                    c.state["games"][&g.key]["status"] = json!("ack_uncertain");
                    c.need_reconcile = true;
                    c.stage(&g.key, "ACK_UNCERTAIN");
                } else {
                    c.state["games"][&g.key]["status"] = json!("rejected"); c.state["games"][&g.key]["closed"] = json!(true); c.state["games"][&g.key]["resp"] = resp.clone();
                    c.stage(&g.key, "REJECTED");
                }
                c.journal("BUY_NO_SENT", json!({"game": g.key, "http": code, "order_id": resp["order_id"], "ack_ms": ((tack - tsend) * 1000.0).round(), "signal_to_send_ms": ((tsend - t) * 1000.0).round(), "resp": if code == 200 || code == 201 { Value::Null } else { resp.clone() }}));
                c.save();
            }
        }

        // ---- manage the (shadow or demo) position
        if c.state["games"].get(&g.key).is_some() {
            let posted = c.g(&g.key)["posted_ts"].as_f64().unwrap_or(t);
            let d = if c.g(&g.key)["dog_home"] == json!(true) { Side::Home } else { Side::Away };
            let lead_now = lead(d, g.hs, g.as_);
            if c.g(&g.key)["confirmed_ts"].is_null() && lead_now == 2 {
                c.state["games"][&g.key]["confirmed_ts"] = json!(t);
                c.journal("ESPN_CONFIRMED", json!({"game": g.key, "espn_lag_after_post_s": t - posted, "espn_age_s": espn_age}));
            }
            let opp_q = c.opp_quote(g, d);
            let fair = live.as_ref().map(|l| fair_dog(l.p_home, d));
            if let Some(f) = fair { c.state["games"][&g.key]["fair_now"] = json!(f); }
            let open = c.g(&g.key)["closed"] != json!(true);
            if open {
                if c.g(&g.key)["stage"] == json!("ACK_UNCERTAIN") && c.g(&g.key)["order_id"].is_null() {
                    if t - posted > 30.0 { c.state["games"][&g.key]["closed"] = json!(true); c.journal("ACK_UNRESOLVED", json!({"game": g.key})); }
                    else if c.throttled(&format!("{}:recon", g.key), 3.0) { c.need_reconcile = true; }
                } else {
                    let m = ManageInputs { now: t, posted_ts: posted, game_state: g.state.clone(), period: g.period, remaining_s: g.remaining, lead_now,
                        lead_at_post: c.g(&g.key)["lead_at_post"].as_i64().unwrap_or(1), confirmed_ts: c.g(&g.key)["confirmed_ts"].as_f64(),
                        fair_underdog: fair, pin_age_s: pin_age, kalshi_age_s: kalshi_age, opp: opp_of(&opp_q) };
                    if let Some(r) = cancel_reason(&m) { cancel_order(c, &g.key, r); } else { refresh_order(c, &g.key, false); poll_sim(c, &g.key, false); }
                }
            } else if g.state != "post" && c.g(&g.key)["sim_qty"].as_f64().unwrap_or(0.0) > 0.0 { poll_sim(c, &g.key, false); }   // carry the simulated inventory to settlement
            if g.state == "post" {
                if c.g(&g.key)["exits_cancelled"].is_null() {
                    if let Some(arr) = c.g(&g.key)["exits"].as_array().cloned() { for x in arr { if let (Some(oid), Some(dm)) = (x["order_id"].as_str(), c.demo.as_ref()) { let _ = dm.cancel(oid); } } }
                    c.state["games"][&g.key]["exits_cancelled"] = json!(t);
                }
                if c.g(&g.key)["closed"] != json!(true) { cancel_order(c, &g.key, "FINAL"); }
                if c.g(&g.key)["ledger_done"].is_null() { ledger(c, &g.key, g); }
            }
            // post-signal markouts (production quotes), regardless of order outcome
            let sig = c.g(&g.key)["signal_ts"].as_f64().unwrap_or(posted);
            let bid_c = c.g(&g.key)["bid_c"].as_i64().unwrap_or(0);
            for h in MARKOUT_S {
                let done = c.g(&g.key)["markouts"].as_array().map_or(false, |a| a.iter().any(|x| x["h"].as_f64() == Some(h)));
                if !done && t - sig >= h && t - sig < h + 5.0 {
                    let row = json!({"h": h, "t": t, "opp": qj(&opp_q), "no_mid": opp_of(&opp_q).filter(|o| o.valid()).map(|o| o.no_mid()), "fair_dog": fair, "bid_c": bid_c});
                    if let Some(a) = c.state["games"][&g.key]["markouts"].as_array_mut() { a.push(row.clone()); }
                    c.journal("MARKOUT", json!({"game": g.key, "h": h, "no_mid": row["no_mid"], "fair_dog": fair, "bid_c": bid_c, "opp": row["opp"]}));
                }
            }
            stage_now = c.g(&g.key)["stage"].as_str().unwrap_or("").to_string();
        }
        let entered_now = c.state["games"].get(&g.key).is_some();
        rows.push(json!({"event": g.key, "home": g.home, "away": g.away, "state": g.state, "period": g.period, "clock": g.clock, "hs": g.hs, "as": g.as_,
            "underdog": dog.map(|d| c.side_code(g, d)), "pre_p_home": pre, "pin_fair_home": live.as_ref().map(|l| l.p_home), "pin_age_s": pin_age,
            "pin_score": live.as_ref().and_then(|l| l.pscore), "shock": shock_dbg, "stage": stage_now, "reason": if entered_now { "ENTERED".to_string() } else { reason }, "entered": entered_now}));
    }
    {
        let t = now();
        let mut done = vec![];
        for (i, tr) in c.susp_trackers.iter().enumerate() {
            let mid_of = |q: Option<Quote>| q.filter(|q| q.bid_c > 0 && q.ask_c > q.bid_c).map(|q| (q.bid_c + q.ask_c) as f64 / 2.0);
            let (nh, na) = (mid_of(c.quote_of(&tr.game, &tr.home)), mid_of(c.quote_of(&tr.game, &tr.away)));
            let src = c.quote_of(&tr.game, &tr.home).map(|q| q.src);
            let mv = susp_moved((tr.base_home, tr.base_away), (nh, na), 5.0);
            if mv.is_some() || t - tr.onset > 120.0 { done.push((i, mv, t, nh, na, src)); }
        }
        for (i, mv, tk, nh, na, src) in done.into_iter().rev() {
            let tr = c.susp_trackers.remove(i);
            c.journal("SUSPEND_RESOLVED", json!({"id": tr.id, "game": tr.game, "kalshi_moved_5c": mv.is_some(), "side": mv, "kalshi_minus_suspend_ms": mv.map(|_| (tk - tr.onset) * 1000.0),
                "base_home": tr.base_home, "base_away": tr.base_away, "mid_home": nh, "mid_away": na, "quote_src": src, "note": "REST quotes are 1 s granular; WebSocket frames are not"}));
        }
    }
    track_shocks(c);
    let bench_med: Option<f64> = { let mut v = c.bench_lag_ms.clone(); v.sort_by(|a, b| a.partial_cmp(b).unwrap()); v.get(v.len() / 2).copied() };
    let tmp = c.bot.join("live.tmp");
    if fs::write(&tmp, json!({"ts": t, "espn_age_s": espn_age, "kalshi_age_s": kalshi_age, "ws": {"state": c.ws_state, "tops": c.wtop.len()}, "sse_drops_seen": c.drops_seen, "bench_rest_minus_ws_ms_median": bench_med, "games": rows}).to_string()).is_ok() { let _ = fs::rename(&tmp, c.bot.join("live.json")); }
    Ok(())
}

/// `nhl-h2 ws-check`: verify the WebSocket book on the DEMO host with the demo key. Places and cancels one 1-cent demo bid and measures how long the exchange
/// takes to publish the resulting book deltas on the socket (order ack -> first WS delta), then compares the WS book with REST.
fn ws_check(home: &Path) {
    use std::sync::mpsc::channel;
    let demo = Demo::load(home).expect("demo creds");
    let creds = wsio::load_creds(home, wsio::Env::Demo).expect("demo ws creds");
    let ticker = std::env::var("NHL_WS_CHECK_TICKER").unwrap_or_else(|_| "KXNHLGAME-26NOV12NYILA-NYI".to_string());
    let (ttx, trx) = channel::<Vec<String>>();
    let (otx, orx) = channel::<wsio::Out>();
    wsio::spawn(creds, trx, otx);
    ttx.send(vec![ticker.clone()]).unwrap();
    let mut feed = ws::Feed::default();
    let mut events: Vec<(f64, std::time::Instant, ws::WsEvent)> = vec![];
    let t0 = std::time::Instant::now();
    let pump = |feed: &mut ws::Feed, ev: &mut Vec<(f64, std::time::Instant, ws::WsEvent)>, secs: f64| {
        let end = std::time::Instant::now() + Duration::from_secs_f64(secs);
        while std::time::Instant::now() < end {
            match orx.recv_timeout(Duration::from_millis(50)) {
                Ok(wsio::Out::Ws { ev: e, recv, mono }) => { let _ = feed; ev.push((recv, mono, e)); }
                Ok(wsio::Out::Conn(s)) => println!("[ws-check] conn: {s}"),
                Err(_) => {}
            }
        }
    };
    pump(&mut feed, &mut events, 6.0);
    let snaps = events.iter().filter(|(_, _, e)| matches!(e, ws::WsEvent::Top { snapshot: true, .. })).count();
    println!("[ws-check] after {:.1}s: {} frames, {} snapshots, subscribed={:?}", t0.elapsed().as_secs_f64(),
        events.len(), snaps, events.iter().filter_map(|(_, _, e)| if let ws::WsEvent::Subscribed { channel, sid } = e { Some((channel.clone(), *sid)) } else { None }).collect::<Vec<_>>());
    let mark = events.len();
    let (ts, tm) = (now(), std::time::Instant::now());
    let (code, resp) = demo.bid_yes(&ticker, 1, 1, &format!("nhl-gc-{}", (ts * 1000.0) as u64));
    let ack_ms = tm.elapsed().as_secs_f64() * 1000.0;
    println!("[ws-check] bid 1c http={code} ack_ms={ack_ms:.0}");
    pump(&mut feed, &mut events, 3.0);
    let d1 = events[mark..].iter().find(|(_, _, e)| matches!(e, ws::WsEvent::Delta { .. })).map(|(r, m, e)| (m.duration_since(tm).as_secs_f64() * 1000.0, r - ts, e.clone()));
    println!("[ws-check] first book event after order send: {:?}", d1.map(|(ms, wall, e)| format!("{ms:.0} ms mono / {wall:.3}s wall: {e:?}")));
    let mark2 = events.len();
    if let Some(oid) = resp["order_id"].as_str() {
        let tm2 = std::time::Instant::now();
        let (cc, _) = demo.cancel(oid);
        println!("[ws-check] cancel http={cc} ack_ms={:.0}", tm2.elapsed().as_secs_f64() * 1000.0);
        pump(&mut feed, &mut events, 3.0);
        let d2 = events[mark2..].iter().find(|(_, _, e)| matches!(e, ws::WsEvent::Delta { .. })).map(|(_, m, e)| (m.duration_since(tm2).as_secs_f64() * 1000.0, e.clone()));
        println!("[ws-check] first book event after cancel: {:?}", d2);
    }
    for (_, _, e) in events.iter() { if matches!(e, ws::WsEvent::Gap { .. } | ws::WsEvent::Corrupt { .. } | ws::WsEvent::Error(_)) { println!("[ws-check] PROBLEM {e:?}"); } }
    println!("[ws-check] total events {}", events.len());
}

/// underdog lead on Pinnacle's own live score (SSE drops carry home_score/away_score; the REST board may too), if fresh
fn pin_score_lead(c: &Ctx, g: &Game, dog: Option<Side>, live: &Option<PinLive>) -> Option<i64> {
    let d = dog?;
    if let Some((hs, as_, t)) = c.sse_pscore.get(&(g.home.clone(), g.away.clone())) { if now() - t <= 60.0 { return Some(lead(d, *hs, *as_)); } }
    live.as_ref().and_then(|l| l.pscore).map(|(hs, as_)| lead(d, hs, as_))
}

/// `nhl-h2 replay [events.jsonl ...] [--out results.jsonl]`: deterministic tick-level replay of recorded events over thresholds 3/5/7 pp x latencies 100/300/500/1000/2000 ms x 4 exit policies.
fn replay_cmd(home: &Path, args: &[String]) {
    let data = PathBuf::from(std::env::var("NHL_DATA").unwrap_or_else(|_| format!("{}/MomentoArchive/divergence/nhl", home.display())));
    let mut files: Vec<PathBuf> = vec![];
    let mut out: Option<PathBuf> = None;
    let mut it = args.iter().skip_while(|a| *a != "replay").skip(1);
    while let Some(a) = it.next() { if a == "--out" { out = it.next().map(PathBuf::from); } else { files.push(PathBuf::from(a)); } }
    if files.is_empty() { if let Ok(rd) = fs::read_dir(data.join("bot/events")) { files = rd.filter_map(|e| e.ok().map(|e| e.path())).filter(|p| p.extension().map_or(false, |x| x == "jsonl")).collect(); files.sort(); } }
    let mut events: Vec<Value> = vec![];
    for f in &files { if let Ok(s) = fs::read_to_string(f) { events.extend(s.lines().filter_map(|l| serde_json::from_str(l).ok())); } }
    let rows = replay::run_all(&events, &Params::default());
    let lines: Vec<String> = rows.iter().map(|r| replay::to_json(r).to_string()).collect();
    match &out { Some(p) => { let _ = fs::write(p, lines.join("\n") + "\n"); } None => { for l in &lines { println!("{l}"); } } }
    eprintln!("[replay] {} events from {} files -> {} candidate rows (shadow fills only)", events.len(), files.len(), rows.len());
}

/// `nhl-h2 ws-observe [seconds]`: PRODUCTION market-data observation with the key named by NHL_WS_SECRET (handshake signing only; no order code is reachable from this path).
/// Subscribes to every open KXNHLGAME market, then reports frame counts, sequence problems, WS-vs-REST top-of-book agreement and the REST-minus-WS change lag.
fn ws_observe(home: &Path, secs: f64) {
    use std::sync::mpsc::channel;
    let creds = wsio::load_creds(home, wsio::Env::Prod).unwrap_or_else(|e| { eprintln!("{e}"); std::process::exit(1) });
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(8)).build();
    let quotes = kalshi_quotes(&agent).expect("rest quotes");
    let tickers: Vec<String> = quotes.values().flat_map(|m| m.values().map(|q| q.ticker.clone())).collect();
    println!("[ws-observe] {} open KXNHLGAME markets", tickers.len());
    let (ttx, trx) = channel::<Vec<String>>();
    let (otx, orx) = channel::<wsio::Out>();
    wsio::spawn(creds, trx, otx);
    ttx.send(tickers.clone()).unwrap();
    let mut tops: HashMap<String, (i64, i64, f64)> = HashMap::new();
    let (mut snaps, mut tops_n, mut deltas, mut trades, mut gaps, mut corrupt, mut errors) = (0, 0, 0, 0, 0, 0, 0);
    let mut rest_prev: HashMap<String, (i64, i64)> = quotes.values().flat_map(|m| m.values().map(|q| (q.ticker.clone(), (q.bid_c, q.ask_c)))).collect();
    let mut wchange: HashMap<String, f64> = HashMap::new();
    let mut lags: Vec<f64> = vec![];
    let end = std::time::Instant::now() + Duration::from_secs_f64(secs);
    let mut last_rest = std::time::Instant::now();
    while std::time::Instant::now() < end {
        match orx.recv_timeout(Duration::from_millis(100)) {
            Ok(wsio::Out::Conn(s)) => println!("[ws-observe] conn: {s}"),
            Ok(wsio::Out::Ws { ev, recv, .. }) => match ev {
                ws::WsEvent::Top { ticker, top, snapshot, .. } => {
                    if snapshot { snaps += 1; } else { tops_n += 1; }
                    wchange.insert(ticker.clone(), recv);
                    if let Some((b, a)) = top.and_then(|t| t.cents()) { tops.insert(ticker, (b, a, recv)); } else { tops.remove(&ticker); }
                }
                ws::WsEvent::Delta { .. } => deltas += 1, ws::WsEvent::Trade { .. } => trades += 1,
                ws::WsEvent::Gap { .. } => gaps += 1, ws::WsEvent::Corrupt { .. } => corrupt += 1, ws::WsEvent::Error(e) => { errors += 1; println!("[ws-observe] error {e}"); }
                ws::WsEvent::Subscribed { channel, sid } => println!("[ws-observe] subscribed {channel} sid {sid}"),
            },
            Err(_) => {}
        }
        if last_rest.elapsed() >= Duration::from_secs(1) {
            last_rest = std::time::Instant::now();
            if let Ok(q) = kalshi_quotes(&agent) {
                let t = now();
                for qq in q.values().flat_map(|m| m.values()) {
                    let cur = (qq.bid_c, qq.ask_c);
                    if rest_prev.insert(qq.ticker.clone(), cur).map_or(false, |p| p != cur) { if let Some(w) = wchange.get(&qq.ticker) { if t - w >= 0.0 && t - w < 5.0 { lags.push((t - w) * 1000.0); } } }
                }
            }
        }
    }
    let rest_now = kalshi_quotes(&agent).unwrap_or_default();
    let (mut both, mut same) = (0, 0);
    for q in rest_now.values().flat_map(|m| m.values()) { if let Some((b, a, _)) = tops.get(&q.ticker) { both += 1; if *b == q.bid_c && *a == q.ask_c { same += 1; } } }
    lags.sort_by(|a, b| a.partial_cmp(b).unwrap());
    println!("[ws-observe] snapshots={snaps} top_changes={tops_n} deltas={deltas} trades={trades} gaps={gaps} corrupt={corrupt} errors={errors}");
    println!("[ws-observe] WS tops for {} / {} markets; REST agreement {same}/{both} at the end", tops.len(), tickers.len());
    println!("[ws-observe] REST-first-seen minus WS-change lag (ms): n={} median={:?} max={:?} (positive = WebSocket earlier; REST is a 1 Hz snapshot so it can only lag)",
        lags.len(), lags.get(lags.len() / 2), lags.last());
}

fn env_f(k: &str, d: f64) -> f64 { std::env::var(k).ok().and_then(|s| s.parse().ok()).unwrap_or(d) }

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let home = PathBuf::from(std::env::var("HOME").expect("HOME"));
    if args.iter().any(|a| a == "ws-check") { ws_check(&home); return; }
    if args.iter().any(|a| a == "ws-observe") { ws_observe(&home, args.iter().filter_map(|a| a.parse::<f64>().ok()).next().unwrap_or(60.0)); return; }
    if args.iter().any(|a| a == "replay") { replay_cmd(&home, &args); return; }
    let data = PathBuf::from(std::env::var("NHL_DATA").unwrap_or_else(|_| format!("{}/MomentoArchive/divergence/nhl", home.display())));
    let bot = data.join("bot");
    fs::create_dir_all(&bot).unwrap();
    // shadow simulation is the DEFAULT; demo orders need an explicit switch (--demo or NHL_DEMO_ORDERS=1). Production is not reachable from this binary.
    let want_demo = (args.iter().any(|a| a == "--demo") || std::env::var("NHL_DEMO_ORDERS").map_or(false, |v| v == "1")) && !args.iter().any(|a| a == "--shadow");
    let d0 = Params::default();
    let p = Params { usd: env_f("NHL_BOT_USD", d0.usd).min(10.0), shock_pp: env_f("NHL_SHOCK_PP", d0.shock_pp), min_div: env_f("NHL_MIN_DIV", d0.min_div),
        net_edge_c: env_f("NHL_NET_EDGE_C", d0.net_edge_c), buffer_c: env_f("NHL_BUFFER_C", d0.buffer_c), maker_rate: env_f("NHL_MAKER_FEE_RATE", d0.maker_rate),
        policy: std::env::var("NHL_QUOTE_POLICY").ok().and_then(|s| s.chars().next()).filter(|c| "ABC".contains(*c)).unwrap_or(d0.policy),
        require_lead1: std::env::var("NHL_REQUIRE_ESPN_LEAD1").map_or(true, |v| v != "0"), allow_unverified: std::env::var("NHL_ALLOW_UNVERIFIED").map_or(false, |v| v == "1") };
    let exit_policy = EXIT_POLICIES.iter().find(|e| Some(e.name.to_string()) == std::env::var("NHL_EXIT_POLICY").ok()).map(|e| e.name).unwrap_or("GAIN_2C");
    let cfg = Cfg { p: p.clone(), demo: want_demo, latency_s: env_f("NHL_EXEC_LATENCY_MS", 300.0) / 1000.0, exit_policy };
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(8)).build();
    let demo = if !want_demo { None } else {
        let d = Demo::load(&home).unwrap_or_else(|e| { eprintln!("{e}"); std::process::exit(1) });
        let (code, b) = d.call("GET", "/portfolio/balance", None);
        if code != 200 { eprintln!("demo auth failed: {code} {b}"); std::process::exit(1); }
        println!("[fastpuck] DEMO orders enabled, balance={}", b["balance_dollars"]);
        Some(d)
    };
    println!("[fastpuck] start mode={} params={:?} latency_ms={} exit_policy={}", if want_demo { "DEMO" } else { "SHADOW" }, p, cfg.latency_s * 1000.0, exit_policy);
    let state: Value = fs::read_to_string(bot.join("state.json")).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(json!({}));
    let mut c = Ctx { data, bot, cfg, demo, agent, state, games: vec![], last_espn: 0.0, espn_ok: None, prev_scores: HashMap::new(), quotes: HashMap::new(),
        last_kq: 0.0, kq_ok: None, hist: HashMap::new(), last_rt: HashMap::new(), last_shock: HashMap::new(), last_log: HashMap::new(), last_orders: HashMap::new(),
        last_trades: HashMap::new(), need_reconcile: true, pin_cache: None, drops_off: None, sse_pscore: HashMap::new(), src_log: HashMap::new(), trackers: vec![], qhist: HashMap::new(),
        ws_rx: None, ws_tx: None, ws_tickers: vec![], ws_state: "off".into(), wtop: HashMap::new(), wchange: HashMap::new(), rest_top: HashMap::new(), bench_lag_ms: vec![], drops_seen: 0, ev_day: String::new(), susp_prev: HashMap::new(), susp_trackers: vec![] };
    // optional Kalshi WebSocket observation: NHL_WS_ENV=demo (verification) | prod (needs ~/.kalshi/ws-observe.{pem,id}, provided by the owner). Never used for orders.
    if let Ok(e) = std::env::var("NHL_WS_ENV") {
        let env = if e == "prod" { wsio::Env::Prod } else { wsio::Env::Demo };
        match wsio::load_creds(&home, env) {
            Ok(cr) => { let (ttx, trx) = std::sync::mpsc::channel(); let (otx, orx) = std::sync::mpsc::channel(); wsio::spawn(cr, trx, otx); c.ws_tx = Some(ttx); c.ws_rx = Some(orx); c.ws_state = "starting".into(); }
            Err(err) => { c.ws_state = format!("disabled: {err}"); c.journal("WS_DISABLED", json!({"env": e, "err": err})); }
        }
    }
    for k in ["games", "pre"] { if !c.state[k].is_object() { c.state[k] = json!({}); } }
    let _ = VecDeque::<u8>::new();
    let mut errs = 0u32;
    let mut last_hb = 0.0f64;
    loop {
        // a panic in one tick (e.g. an unexpected feed shape at the first live game) is journaled and survived: the recorder must not die at puck drop
        let r = match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| tick(&mut c))) { Ok(r) => r, Err(_) => Err("PANIC in tick (see log)".to_string()) };
        let last_err = match r { Ok(()) => { errs = 0; None } Err(e) => { errs += 1; if matches!(errs, 1 | 10 | 100) { c.journal("ERROR", json!({"err": e})); } Some(e) } };
        if now() - last_hb >= 1.0 {
            last_hb = now();
            c.state["hb"] = json!({"ts": now(), "pid": std::process::id(), "dry": c.demo.is_none(), "mode": if c.demo.is_some() { "DEMO" } else { "SHADOW" }, "armed": !c.data.join("DISARM").exists(),
                "err": last_err, "engine": "fastpuck-goalshock-rust-v1.1", "ws": c.ws_state});
            c.save();
        }
        std::thread::sleep(Duration::from_secs_f64(if errs == 0 { TICK_S } else { (TICK_S * 2.0 * errs as f64).min(30.0) }));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn teams() { assert_eq!(team_code("Tampa Bay Lightning"), Some("TB")); assert_eq!(team_code("Utah Mammoth"), Some("UTA")); assert_eq!(team_code("Quebec Remparts"), None); assert_eq!(espn_code("UTAH"), "UTA"); }
    #[test] fn ticker() { assert_eq!(event_ticker("BUF", "TB", "2026-11-12T00:00Z").unwrap(), "KXNHLGAME-26NOV11TBBUF"); }
    #[test] fn sse_moneyline_drop_schema_is_parsed() {
        // a REAL frame recorded from the pinnodds SSE odds-drop feed on 2026-11-11 (price_x = dropped outcome's new price, price_y = other side)
        let d: Value = serde_json::from_str(r#"{"id":1639984921,"home":"Edmonton Oilers","away":"Philadelphia Flyers","league":"NHL","outcome":"Home","from_price":1.555,"to_price":1.537,"price_x":1.537,"price_y":2.66,"nvp":1.5647673334836913,"alerted_ms":1794436410716,"dispatched_ms":null,"flushed_ms":null,"home_score":null,"away_score":null,"starts":1794449220,"interval":9834,"src":"prematch","recv":1794436410.819,"mono":1.0}"#).unwrap();
        let (h, a, p, rt, px, py) = parse_drop(&d).unwrap();
        assert_eq!((h, a), ("EDM", "PHI")); assert!((rt - 1794436410.819).abs() < 1e-9); assert_eq!((px, py), (1.537, 2.66));
        assert!(p > 0.60 && p < 0.66 && (p - 1.0 / 1.5647673334836913).abs() < 0.02, "{p}");           // close to the provider's own no-vig price
        let mut away = d.clone(); away["outcome"] = json!("Away"); assert!((parse_drop(&away).unwrap().2 - (1.0 - p)).abs() < 1e-12);       // the Away outcome maps to 1 - P(home)
        let mut other = d.clone(); other["league"] = json!("KHL"); assert!(parse_drop(&other).is_none());
        let mut bad = d.clone(); bad["outcome"] = json!("Over"); assert!(parse_drop(&bad).is_none());
        // local receipt vs the provider's alert stamp: 103 ms on this frame
        assert!(((rt * 1000.0) - 1794436410716.0 - 103.0).abs() < 1.0);
    }
    #[test] fn first_by_source_attributes_the_earlier_receipt() {
        let log = vec![(10.0, 0.40, "rest"), (20.0, 0.40, "rest"), (21.30, 0.52, "sse"), (22.10, 0.52, "rest")];
        let (sse, rest) = first_by_source(&log, Side::Home, 20.0, 0.05);
        assert_eq!((sse, rest), (Some(21.30), Some(22.10)));                                 // SSE showed the +12pp move 0.8 s before REST
        let (sse2, rest2) = first_by_source(&log, Side::Away, 20.0, 0.05); assert_eq!((sse2, rest2), (None, None));    // the away side did not rise
    }
    #[test] fn suspension_follow_through_detection() {
        assert_eq!(susp_moved((Some(60.0), Some(38.0)), (Some(61.0), Some(37.5)), 5.0), None);
        assert_eq!(susp_moved((Some(60.0), Some(38.0)), (Some(72.0), Some(26.0)), 5.0), Some("home"));
        assert_eq!(susp_moved((Some(60.0), Some(38.0)), (Some(60.5), Some(31.0)), 5.0), Some("away"));
        assert_eq!(susp_moved((None, Some(38.0)), (Some(70.0), Some(38.0)), 5.0), None);       // no baseline, no claim
    }
    #[test] fn fair() { assert!((fair_dog(0.3, Side::Home) - 0.3).abs() < 1e-12); assert!((fair_dog(0.3, Side::Away) - 0.7).abs() < 1e-12); }
    #[test] fn timestamps_parse() { assert!((parse_iso("2026-11-12T00:00:01.500Z").unwrap() - 1794441601.5).abs() < 1e-6); }
    #[test] fn demo_host_is_hardcoded_and_never_production() { assert_eq!(DEMO_HOST, "https://demo-api.kalshi.co"); assert!(!DEMO_HOST.contains("elections")); }
}
