//! The ONLY commands this collector can put on the wire, and an allowlist that is enforced
//! twice: the typed [`Command`] constructors cannot express anything else, and
//! [`check_allowed`] re-validates the final JSON text immediately before every send.
//!
//! Allowed: `subscribe`, `unsubscribe`, `update_subscription` (actions `add_markets`,
//! `delete_markets`, `get_snapshot`) on channels `orderbook_delta`, `trade`, `ticker`,
//! `market_lifecycle_v2`. There is no trading or account surface here.

use serde_json::{Map, Value, json};

pub const ALLOWED_COMMANDS: [&str; 3] = ["subscribe", "unsubscribe", "update_subscription"];
pub const ALLOWED_CHANNELS: [&str; 4] =
    ["orderbook_delta", "trade", "ticker", "market_lifecycle_v2"];
pub const ALLOWED_ACTIONS: [&str; 3] = ["add_markets", "delete_markets", "get_snapshot"];

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Channel {
    OrderbookDelta,
    Trade,
    Ticker,
    MarketLifecycleV2,
}

impl Channel {
    pub fn as_str(self) -> &'static str {
        match self {
            Channel::OrderbookDelta => "orderbook_delta",
            Channel::Trade => "trade",
            Channel::Ticker => "ticker",
            Channel::MarketLifecycleV2 => "market_lifecycle_v2",
        }
    }

    pub fn parse(s: &str) -> Option<Channel> {
        match s {
            "orderbook_delta" => Some(Channel::OrderbookDelta),
            "trade" => Some(Channel::Trade),
            "ticker" => Some(Channel::Ticker),
            "market_lifecycle_v2" => Some(Channel::MarketLifecycleV2),
            _ => None,
        }
    }

    /// Channels that take a `market_tickers` filter (lifecycle is global).
    pub fn market_filtered(self) -> bool {
        !matches!(self, Channel::MarketLifecycleV2)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UpdateAction {
    AddMarkets,
    DeleteMarkets,
    GetSnapshot,
}

impl UpdateAction {
    pub fn as_str(self) -> &'static str {
        match self {
            UpdateAction::AddMarkets => "add_markets",
            UpdateAction::DeleteMarkets => "delete_markets",
            UpdateAction::GetSnapshot => "get_snapshot",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Command {
    /// `market_tickers` empty = no filter field (market_lifecycle_v2).
    Subscribe {
        id: u64,
        channel: Channel,
        market_tickers: Vec<String>,
    },
    Unsubscribe {
        id: u64,
        sids: Vec<u64>,
    },
    Update {
        id: u64,
        sid: u64,
        action: UpdateAction,
        market_tickers: Vec<String>,
    },
}

impl Command {
    pub fn id(&self) -> u64 {
        match self {
            Command::Subscribe { id, .. }
            | Command::Unsubscribe { id, .. }
            | Command::Update { id, .. } => *id,
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            Command::Subscribe { .. } => "subscribe",
            Command::Unsubscribe { .. } => "unsubscribe",
            Command::Update { .. } => "update_subscription",
        }
    }

    pub fn to_json(&self) -> Value {
        match self {
            Command::Subscribe {
                id,
                channel,
                market_tickers,
            } => {
                let mut params = Map::new();
                params.insert("channels".into(), json!([channel.as_str()]));
                if !market_tickers.is_empty() {
                    params.insert("market_tickers".into(), json!(market_tickers));
                }
                json!({"id": id, "cmd": "subscribe", "params": Value::Object(params)})
            }
            Command::Unsubscribe { id, sids } => {
                json!({"id": id, "cmd": "unsubscribe", "params": {"sids": sids}})
            }
            Command::Update {
                id,
                sid,
                action,
                market_tickers,
            } => json!({
                "id": id,
                "cmd": "update_subscription",
                "params": {"sids": [sid], "market_tickers": market_tickers, "action": action.as_str()},
            }),
        }
    }

    pub fn to_text(&self) -> String {
        self.to_json().to_string()
    }
}

/// Validate a command text against the allowlist. Anything not explicitly allowed is refused.
pub fn check_allowed(text: &str) -> Result<(), String> {
    let v: Value = serde_json::from_str(text).map_err(|e| format!("not json: {e}"))?;
    let obj = v.as_object().ok_or("command is not an object")?;
    if obj
        .keys()
        .any(|k| !matches!(k.as_str(), "id" | "cmd" | "params"))
    {
        return Err("unexpected top-level key".into());
    }
    if !obj.get("id").is_some_and(Value::is_u64) {
        return Err("id must be an unsigned integer".into());
    }
    let cmd = obj
        .get("cmd")
        .and_then(Value::as_str)
        .ok_or("missing cmd")?;
    if !ALLOWED_COMMANDS.contains(&cmd) {
        return Err(format!("command not allowed: {cmd}"));
    }
    let params = obj
        .get("params")
        .and_then(Value::as_object)
        .ok_or("missing params")?;
    let allowed_keys: &[&str] = match cmd {
        "subscribe" => &["channels", "market_tickers"],
        "unsubscribe" => &["sids"],
        _ => &["sids", "market_tickers", "action"],
    };
    if let Some(k) = params.keys().find(|k| !allowed_keys.contains(&k.as_str())) {
        return Err(format!("param not allowed: {k}"));
    }
    let strings = |key: &str| -> Result<Vec<&str>, String> {
        match params.get(key) {
            None => Ok(Vec::new()),
            Some(Value::Array(a)) => a
                .iter()
                .map(|x| x.as_str().ok_or_else(|| format!("{key} must be strings")))
                .collect(),
            Some(_) => Err(format!("{key} must be an array")),
        }
    };
    let sids_ok = || -> Result<(), String> {
        match params.get("sids") {
            Some(Value::Array(a)) if !a.is_empty() && a.iter().all(Value::is_u64) => Ok(()),
            _ => Err("sids must be a non-empty array of unsigned integers".into()),
        }
    };
    match cmd {
        "subscribe" => {
            let channels = strings("channels")?;
            if channels.is_empty() {
                return Err("channels required".into());
            }
            if let Some(c) = channels.iter().find(|c| !ALLOWED_CHANNELS.contains(c)) {
                return Err(format!("channel not allowed: {c}"));
            }
            let _ = strings("market_tickers")?;
        }
        "unsubscribe" => sids_ok()?,
        _ => {
            sids_ok()?;
            let action = params
                .get("action")
                .and_then(Value::as_str)
                .ok_or("action required")?;
            if !ALLOWED_ACTIONS.contains(&action) {
                return Err(format!("action not allowed: {action}"));
            }
            if strings("market_tickers")?.is_empty() {
                return Err("market_tickers required".into());
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_typed_command_passes_the_allowlist() {
        let tickers = vec!["KXNBAGAME-26OCT06MIATOR-MIA".to_string()];
        let cmds = [
            Command::Subscribe {
                id: 1,
                channel: Channel::OrderbookDelta,
                market_tickers: tickers.clone(),
            },
            Command::Subscribe {
                id: 2,
                channel: Channel::Trade,
                market_tickers: tickers.clone(),
            },
            Command::Subscribe {
                id: 3,
                channel: Channel::Ticker,
                market_tickers: tickers.clone(),
            },
            Command::Subscribe {
                id: 4,
                channel: Channel::MarketLifecycleV2,
                market_tickers: vec![],
            },
            Command::Unsubscribe {
                id: 5,
                sids: vec![7],
            },
            Command::Update {
                id: 6,
                sid: 7,
                action: UpdateAction::AddMarkets,
                market_tickers: tickers.clone(),
            },
            Command::Update {
                id: 7,
                sid: 7,
                action: UpdateAction::DeleteMarkets,
                market_tickers: tickers.clone(),
            },
            Command::Update {
                id: 8,
                sid: 7,
                action: UpdateAction::GetSnapshot,
                market_tickers: tickers,
            },
        ];
        for c in &cmds {
            check_allowed(&c.to_text()).unwrap_or_else(|e| panic!("{}: {e}", c.to_text()));
        }
        assert_eq!(
            cmds[3].to_text(),
            r#"{"cmd":"subscribe","id":4,"params":{"channels":["market_lifecycle_v2"]}}"#
        );
    }

    #[test]
    fn allowlist_constants_are_exactly_the_documented_surface() {
        assert_eq!(
            ALLOWED_COMMANDS,
            ["subscribe", "unsubscribe", "update_subscription"]
        );
        assert_eq!(
            ALLOWED_CHANNELS,
            ["orderbook_delta", "trade", "ticker", "market_lifecycle_v2"]
        );
        assert_eq!(
            ALLOWED_ACTIONS,
            ["add_markets", "delete_markets", "get_snapshot"]
        );
        for c in [
            Channel::OrderbookDelta,
            Channel::Trade,
            Channel::Ticker,
            Channel::MarketLifecycleV2,
        ] {
            assert!(ALLOWED_CHANNELS.contains(&c.as_str()));
            assert_eq!(Channel::parse(c.as_str()), Some(c));
        }
    }
}
