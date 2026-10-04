//! Durable order-intent outbox. Persist before any send. Not the replay WAL.

use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::fs::OpenOptions;
use std::path::{Path, PathBuf};

use momento_strategy_nba::OrderSpec;
use momento_strategy_nba::live_v1::Action;

/// Compile-time reminder: this crate's production venue still refuses sends.
pub const PRODUCTION_SENDS_DISABLED: bool = true;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum OutboxState {
    Queued,
    Persisted,
    Sending,
    Unknown,
    Acknowledged,
    Resting,
    Partial,
    Filled,
    CancelPending,
    Canceled,
    Expired,
    Rejected,
    SendingBlockedProductionCompiledOut,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct OutboxItem {
    pub id: String,
    pub at_ms: i64,
    pub action: Action,
    pub state: OutboxState,
    #[serde(default)]
    pub client_order_id: Option<String>,
}

pub struct OrderOutbox {
    path: PathBuf,
    items: VecDeque<OutboxItem>,
    cap: usize,
    poisoned: bool,
    handle: Option<crate::durable::AppendHandle>,
    pub fault: Option<crate::durable::IoFault>,
}

impl OrderOutbox {
    pub fn open(dir: &Path, cap: usize) -> Result<Self, String> {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        let path = dir.join("order_outbox.jsonl");
        let mut items = VecDeque::new();
        if path.exists() {
            let mut bytes = std::fs::read(&path).map_err(|e| e.to_string())?;
            if !bytes.is_empty() && bytes.last() != Some(&b'\n') {
                // A partial final row was never fsynced as a whole. The WAL holds every intent, and
                // recovery re-persists any intent missing here, so the partial tail is dropped.
                let keep = bytes.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
                bytes.truncate(keep);
                let f = OpenOptions::new()
                    .write(true)
                    .open(&path)
                    .map_err(|e| e.to_string())?;
                f.set_len(keep as u64).map_err(|e| e.to_string())?;
                f.sync_all().map_err(|e| e.to_string())?;
            }
            for line in bytes.split(|b| *b == b'\n').filter(|l| !l.is_empty()) {
                let item: OutboxItem =
                    serde_json::from_slice(line).map_err(|e| format!("OUTBOX_CORRUPT:{e}"))?;
                items.push_back(item);
            }
        }
        let handle = crate::durable::open_append_handle(&path).ok();
        Ok(Self {
            path,
            items,
            cap,
            poisoned: false,
            handle,
            fault: None,
        })
    }

    pub fn enqueue(&mut self, at_ms: i64, action: Action) -> Result<OutboxItem, String> {
        if let Action::Block { event_id, reason } = &action {
            // A standing block is one fact, not one row per tick.
            if self.items.iter().any(|i| {
                matches!(&i.action, Action::Block { event_id: e, reason: r }
                    if e == event_id && r == reason)
            }) {
                return Ok(self.items.back().cloned().expect("non-empty"));
            }
        }
        if self.items.len() >= self.cap {
            return Err("OUTBOX_BACKPRESSURE".into());
        }
        let client_order_id = match &action {
            Action::Submit { order, .. } => Some(order.client_order_id.clone()),
            Action::Cancel {
                client_order_id, ..
            } => Some(client_order_id.clone()),
            _ => None,
        };
        let item = OutboxItem {
            id: format!("obx-{}", self.items.len() + 1),
            at_ms,
            action,
            state: OutboxState::Queued,
            client_order_id,
        };
        self.append(&item)?;
        self.items.push_back(item.clone());
        Ok(item)
    }

    /// Persist-before-send. AWS builds stay compiled out: never SENDING.
    pub fn dispatch_blocked(&mut self, spec: &OrderSpec) -> Result<OutboxState, String> {
        let _ = spec;
        self.transition_last_submit(OutboxState::SendingBlockedProductionCompiledOut)
    }

    pub fn set_state(
        &mut self,
        client_order_id: &str,
        state: OutboxState,
    ) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, state)
    }

    pub fn count_state(&self, state: &OutboxState) -> usize {
        let mut latest: std::collections::BTreeMap<&str, &OutboxState> = Default::default();
        for i in &self.items {
            if let Some(c) = i.client_order_id.as_deref() {
                latest.insert(c, &i.state);
            }
        }
        latest.values().filter(|s| **s == state).count()
    }

    pub fn contains_client(&self, client_order_id: &str) -> bool {
        self.items
            .iter()
            .any(|i| i.client_order_id.as_deref() == Some(client_order_id))
    }

    pub fn state_of(&self, client_order_id: &str) -> Option<OutboxState> {
        self.items
            .iter()
            .rev()
            .find(|i| i.client_order_id.as_deref() == Some(client_order_id))
            .map(|i| i.state.clone())
    }

    pub fn mark_sending(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Sending)
    }

    pub fn mark_canceled(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Canceled)
    }

    pub fn mark_unknown(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Unknown)
    }

    pub fn mark_acknowledged(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Acknowledged)
    }

    pub fn mark_resting(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Resting)
    }

    pub fn mark_partial(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Partial)
    }

    pub fn mark_filled(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Filled)
    }

    pub fn mark_rejected(&mut self, client_order_id: &str) -> Result<OutboxState, String> {
        self.transition_client(client_order_id, OutboxState::Rejected)
    }

    pub fn unknown_ids(&self) -> Vec<String> {
        self.items
            .iter()
            .filter(|i| i.state == OutboxState::Unknown)
            .filter_map(|i| i.client_order_id.clone())
            .collect()
    }

    pub fn len(&self) -> usize {
        self.items.len()
    }

    fn transition_last_submit(&mut self, state: OutboxState) -> Result<OutboxState, String> {
        let Some(item) = self.items.iter_mut().rev().find(|i| {
            matches!(i.action, Action::Submit { .. })
                && matches!(i.state, OutboxState::Queued | OutboxState::Persisted)
        }) else {
            return Ok(state);
        };
        item.state = state.clone();
        let snap = item.clone();
        self.append(&snap)?;
        Ok(state)
    }

    fn transition_client(
        &mut self,
        client_order_id: &str,
        state: OutboxState,
    ) -> Result<OutboxState, String> {
        let Some(item) = self
            .items
            .iter_mut()
            .rev()
            .find(|i| i.client_order_id.as_deref() == Some(client_order_id))
        else {
            return Err("OUTBOX_UNKNOWN_CLIENT".into());
        };
        if item.state == OutboxState::Unknown && state == OutboxState::Sending {
            return Err("OUTBOX_NO_BLIND_RETRY_WHILE_UNKNOWN".into());
        }
        item.state = state.clone();
        let snap = item.clone();
        self.append(&snap)?;
        Ok(state)
    }

    fn append(&mut self, item: &OutboxItem) -> Result<(), String> {
        if self.poisoned {
            return Err(format!(
                "{}: order outbox poisoned",
                crate::durable::POISONED
            ));
        }
        let line = serde_json::to_vec(item).map_err(|e| e.to_string())?;
        // The WAL is the durable source of truth for every intent (recovery re-persists any intent
        // missing here), so the outbox is written but not fsynced.
        crate::durable::append_line_nosync_handle(
            &self.path,
            &mut self.handle,
            &line,
            self.fault.take(),
        )
        .inspect_err(|e| {
            if e.starts_with(crate::durable::POISONED) {
                self.poisoned = true;
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::live_v1::Action;

    #[test]
    fn persist_before_any_send_and_cap() {
        let dir = std::env::temp_dir().join(format!(
            "momento-outbox-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let mut box_ = OrderOutbox::open(&dir, 2).unwrap();
        box_.enqueue(
            1,
            Action::Block {
                event_id: "g".into(),
                reason: "TEST".into(),
            },
        )
        .unwrap();
        box_.enqueue(
            2,
            Action::Block {
                event_id: "g".into(),
                reason: "TEST2".into(),
            },
        )
        .unwrap();
        assert!(
            box_.enqueue(
                3,
                Action::Block {
                    event_id: "g".into(),
                    reason: "TEST3".into(),
                },
            )
            .is_err()
        );
        drop(box_);
        let box_ = OrderOutbox::open(&dir, 2).unwrap();
        assert_eq!(box_.len(), 2);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn timeout_is_unknown_not_rejected() {
        let dir = std::env::temp_dir().join(format!(
            "momento-outbox-unk-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let mut box_ = OrderOutbox::open(&dir, 8).unwrap();
        box_.enqueue(
            1,
            Action::Cancel {
                event_id: "g".into(),
                client_order_id: "c1".into(),
            },
        )
        .unwrap();
        box_.mark_unknown("c1").unwrap();
        assert_eq!(box_.unknown_ids(), vec!["c1".to_string()]);
        std::fs::remove_dir_all(&dir).ok();
    }
}
