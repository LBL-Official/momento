//! FASTPUCK Goal Shock (nhl-h2): local Pinnacle-led NHL maker engine. SHADOW by default; Kalshi DEMO orders only with an explicit switch; production unreachable.
//! Signal = Pinnacle repricing of the pregame underdog (ingestor board, fast). ESPN (slow) only supplies the pre-shock verified score and confirms later.
//! Kalshi decisions use PRODUCTION public quotes; demo orders go to demo-api.kalshi.co (hard-coded). Modules: fees, policy (quote A/B/C, exits, ledger math), rules.
//! Always records: 1 Hz tape, every Pinnacle shock, every ESPN score change with category, markouts 1/5/10/30/60/180 s, shadow fills/exits, final ledger.
//! Files in $NHL_DATA/bot: state.json, live.json, decisions.jsonl, ledger.jsonl, tape/YYYYMMDD.jsonl. Kill switches: file $NHL_DATA/DISARM, stale Pinnacle/Kalshi feeds.
//! Env (frozen per experiment): NHL_SHOCK_PP, NHL_MIN_DIV, NHL_NET_EDGE_C, NHL_BUFFER_C, NHL_MAKER_FEE_RATE, NHL_QUOTE_POLICY(A|B|C), NHL_EXIT_POLICY, NHL_EXEC_LATENCY_MS, NHL_BOT_USD (<= 10).
mod fees;
mod policy;
mod rules;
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
struct Cfg { p: Params, demo: bool, latency_s: f64, exit_policy: &'static str }

struct Ctx {
    data: PathBuf, bot: PathBuf, cfg: Cfg, demo: Option<Demo>, agent: ureq::Agent, state: Value,
    games: Vec<Game>, last_espn: f64, espn_ok: Option<f64>, prev_scores: HashMap<String, (i64, i64)>,
    quotes: Quotes, last_kq: f64, kq_ok: Option<f64>,
    hist: HashMap<String, Vec<(f64, f64)>>, last_rt: HashMap<String, f64>, last_shock: HashMap<String, f64>,
    last_log: HashMap<String, f64>, last_orders: HashMap<String, f64>, last_trades: HashMap<String, f64>, need_reconcile: bool,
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
        self.quotes.get(&g.key).and_then(|m| m.get(opp)).cloned()
    }
    fn side_code<'a>(&self, g: &'a Game, s: Side) -> &'a str { if s == Side::Home { &g.home } else { &g.away } }
    fn stage(&mut self, key: &str, st: &str) {
        if self.state["games"][key]["stage"] != json!(st) { self.state["games"][key]["stage"] = json!(st); self.journal("STAGE", json!({"game": key, "stage": st})); }
    }
    fn g(&self, key: &str) -> &Value { &self.state["games"][key] }
}

fn qj(q: &Option<Quote>) -> Value { q.as_ref().map_or(Value::Null, |q| json!({"b": q.bid_c, "a": q.ask_c, "bs": q.bid_sz, "as": q.ask_sz})) }
fn opp_of(q: &Option<Quote>) -> Option<Opp> { q.as_ref().map(|q| Opp { yes_bid_c: q.bid_c, yes_ask_c: q.ask_c }) }
fn fair_dog(p_home: f64, dog: Side) -> f64 { if dog == Side::Home { p_home } else { 1.0 - p_home } }
fn parse_iso(s: &str) -> Option<f64> { DateTime::parse_from_rfc3339(s).ok().map(|d| d.timestamp_millis() as f64 / 1000.0) }
fn f64_of(v: &Value) -> Option<f64> { v.as_str().and_then(|s| s.parse::<f64>().ok()).or(v.as_f64()) }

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
                }
                c.games = games;
            }
            Err(e) => { if c.throttled("espn_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "espn"})); } }
        }
    }
    let espn_age = c.espn_ok.map(|x| t - x);
    let pin = read_pin(&c.data);
    if t - c.last_kq >= KALSHI_EVERY_S {
        c.last_kq = t;
        match kalshi_quotes(&c.agent) {
            Ok(q) => { c.quotes = q; c.kq_ok = Some(t); }
            Err(e) => { if c.throttled("k_err", 30.0) { c.journal("ERROR", json!({"err": e, "src": "kalshi"})); } }
        }
        let games = c.games.clone();
        for g in games.iter().filter(|g| g.state == "in") {
            let lv = pin.live.get(&(g.home.clone(), g.away.clone()));
            let evq = c.quotes.get(&g.key);
            let qq = |code: &str| qj(&evq.and_then(|m| m.get(code)).cloned());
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
                let inputs = Inputs { period: g.period, remaining_s: g.remaining, pre_p_home: pre, hs: g.hs, as_: g.as_, shock_side: if trade_shock { Some(side) } else { None },
                    fair_underdog: live.as_ref().map(|l| fair_dog(l.p_home, dog.unwrap_or(side))), pin_age_s: pin_age, opp: dog.and_then(|d| opp_of(&c.opp_quote(g, d))) };
                let ev = evaluate(&inputs, &c.cfg.p);
                let kkey = format!("{}:{}", g.key, c.side_code(g, side));
                if c.last_shock.get(&kkey).map_or(true, |l| t - l >= SHOCK_COOLDOWN_S) {
                    c.last_shock.insert(kkey.clone(), t);
                    let tape = json!({"hist": hist.iter().rev().take(12).collect::<Vec<_>>()});
                    c.journal("PIN_SHOCK", json!({"game": g.key, "side": c.side_code(g, side), "is_underdog": is_dog, "from": sh.from, "to": sh.to, "delta_pp": sh.delta * 100.0,
                        "ge3": sh.delta >= 0.03 - 1e-9, "ge5": sh.delta >= 0.05 - 1e-9, "ge7": sh.delta >= 0.07 - 1e-9, "dt_s": sh.dt_s,
                        "pin_rt": live.as_ref().map(|l| l.rt), "pin_age_s": pin_age, "pin_score": live.as_ref().and_then(|l| l.pscore), "espn_score": [g.hs, g.as_],
                        "period": g.period, "remaining_s": g.remaining, "espn_age_s": espn_age, "eligible": ev.reason, "traded_threshold": c.cfg.p.shock_pp,
                        "opp_quote": qj(&dog.and_then(|d| c.opp_quote(g, d))), "tape": tape}));
                }
                if !is_dog || entered || !trade_shock { continue; }
                reason = if espn_age.map_or(true, |a| a > ESPN_MAX_AGE_S) { "ESPN_STALE".into() } else { ev.reason.clone() };
                if !ev.ok || espn_age.map_or(true, |a| a > ESPN_MAX_AGE_S) { continue; }
                stage_now = "DIVERGENCE_CONFIRMED".into();
                // confirm on a FRESH production book (kill switch: if the fetch fails we do nothing)
                match kalshi_quotes(&c.agent) { Ok(q) => { c.quotes = q; c.kq_ok = Some(now()); } Err(_) => continue }
                let d = dog.unwrap();
                let opp_q = c.opp_quote(g, d);
                let inputs2 = Inputs { opp: opp_of(&opp_q), pin_age_s: live.as_ref().map(|l| now() - l.rt), ..inputs.clone() };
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
    let tmp = c.bot.join("live.tmp");
    if fs::write(&tmp, json!({"ts": t, "espn_age_s": espn_age, "kalshi_age_s": kalshi_age, "games": rows}).to_string()).is_ok() { let _ = fs::rename(&tmp, c.bot.join("live.json")); }
    Ok(())
}

fn env_f(k: &str, d: f64) -> f64 { std::env::var(k).ok().and_then(|s| s.parse().ok()).unwrap_or(d) }

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let home = PathBuf::from(std::env::var("HOME").expect("HOME"));
    let data = PathBuf::from(std::env::var("NHL_DATA").unwrap_or_else(|_| format!("{}/MomentoArchive/divergence/nhl", home.display())));
    let bot = data.join("bot");
    fs::create_dir_all(&bot).unwrap();
    // shadow simulation is the DEFAULT; demo orders need an explicit switch (--demo or NHL_DEMO_ORDERS=1). Production is not reachable from this binary.
    let want_demo = (args.iter().any(|a| a == "--demo") || std::env::var("NHL_DEMO_ORDERS").map_or(false, |v| v == "1")) && !args.iter().any(|a| a == "--shadow");
    let d0 = Params::default();
    let p = Params { usd: env_f("NHL_BOT_USD", d0.usd).min(10.0), shock_pp: env_f("NHL_SHOCK_PP", d0.shock_pp), min_div: env_f("NHL_MIN_DIV", d0.min_div),
        net_edge_c: env_f("NHL_NET_EDGE_C", d0.net_edge_c), buffer_c: env_f("NHL_BUFFER_C", d0.buffer_c), maker_rate: env_f("NHL_MAKER_FEE_RATE", d0.maker_rate),
        policy: std::env::var("NHL_QUOTE_POLICY").ok().and_then(|s| s.chars().next()).filter(|c| "ABC".contains(*c)).unwrap_or(d0.policy),
        require_lead1: std::env::var("NHL_REQUIRE_ESPN_LEAD1").map_or(true, |v| v != "0") };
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
        last_trades: HashMap::new(), need_reconcile: true };
    for k in ["games", "pre"] { if !c.state[k].is_object() { c.state[k] = json!({}); } }
    let _ = VecDeque::<u8>::new();
    let mut errs = 0u32;
    loop {
        let r = tick(&mut c);
        let last_err = match r { Ok(()) => { errs = 0; None } Err(e) => { errs += 1; if matches!(errs, 1 | 10 | 100) { c.journal("ERROR", json!({"err": e})); } Some(e) } };
        c.state["hb"] = json!({"ts": now(), "pid": std::process::id(), "dry": c.demo.is_none(), "mode": if c.demo.is_some() { "DEMO" } else { "SHADOW" }, "armed": !c.data.join("DISARM").exists(),
            "err": last_err, "engine": "fastpuck-goalshock-rust"});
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
    #[test] fn timestamps_parse() { assert!((parse_iso("2026-11-12T00:00:01.500Z").unwrap() - 1794441601.5).abs() < 1e-6); }
    #[test] fn demo_host_is_hardcoded_and_never_production() { assert_eq!(DEMO_HOST, "https://demo-api.kalshi.co"); assert!(!DEMO_HOST.contains("elections")); }
}
