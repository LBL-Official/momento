//! Bounded hand-off between the WebSocket reader and the disk writer.
//!
//! One FIFO (so frames and the QUALITY/CTL records they caused stay in order) with two
//! admission rules: frames are dropped (and counted) once the queue holds `cap_items` items or
//! `cap_bytes` bytes, so the reader NEVER blocks on disk; control records (QUALITY, WS_CTL,
//! REGISTRY) are always admitted up to a hard limit well above the frame cap.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, TryRecvError, channel};
use std::time::Duration;

use crate::tape::KIND_WS_FRAME;

#[derive(Debug)]
pub struct Item {
    pub kind: u8,
    pub conn_gen: u32,
    pub wall_ns: i64,
    pub mono_ns: u64,
    pub payload: Vec<u8>,
    /// Market ticker for the seal index (WS frames).
    pub market: Option<String>,
}

#[derive(Debug, Default)]
pub struct QueueShared {
    pub depth: AtomicUsize,
    pub bytes: AtomicUsize,
    pub max_depth: AtomicUsize,
    pub drops_total: AtomicU64,
    pub drops_bytes: AtomicU64,
    /// Drops not yet reported by a DROPPED_BACKPRESSURE record.
    pub drops_pending: AtomicU64,
    pub control_drops: AtomicU64,
}

#[derive(Clone)]
pub struct Producer {
    tx: Sender<Item>,
    pub shared: Arc<QueueShared>,
    cap_items: usize,
    cap_bytes: usize,
    hard_items: usize,
}

pub struct Consumer {
    rx: Receiver<Item>,
    pub shared: Arc<QueueShared>,
}

pub fn queue(cap_items: usize, cap_bytes: usize) -> (Producer, Consumer) {
    let (tx, rx) = channel();
    let shared = Arc::new(QueueShared::default());
    (
        Producer {
            tx,
            shared: shared.clone(),
            cap_items,
            cap_bytes,
            hard_items: cap_items.saturating_add(100_000),
        },
        Consumer { rx, shared },
    )
}

impl Producer {
    fn admit(&self, item: Item) -> bool {
        let len = item.payload.len();
        let depth = self.shared.depth.fetch_add(1, Ordering::Relaxed) + 1;
        self.shared.bytes.fetch_add(len, Ordering::Relaxed);
        self.shared.max_depth.fetch_max(depth, Ordering::Relaxed);
        if self.tx.send(item).is_err() {
            self.shared.depth.fetch_sub(1, Ordering::Relaxed);
            self.shared.bytes.fetch_sub(len, Ordering::Relaxed);
            return false;
        }
        true
    }

    /// Never blocks. Returns false when the frame was dropped (counted).
    pub fn push_frame(&self, item: Item) -> bool {
        debug_assert_eq!(item.kind, KIND_WS_FRAME);
        let len = item.payload.len();
        if self.shared.depth.load(Ordering::Relaxed) >= self.cap_items
            || self.shared.bytes.load(Ordering::Relaxed) + len > self.cap_bytes
        {
            self.shared.drops_total.fetch_add(1, Ordering::Relaxed);
            self.shared.drops_pending.fetch_add(1, Ordering::Relaxed);
            self.shared
                .drops_bytes
                .fetch_add(len as u64, Ordering::Relaxed);
            return false;
        }
        self.admit(item)
    }

    /// QUALITY / WS_CTL / REGISTRY records: admitted unless the hard limit is hit.
    pub fn push_control(&self, item: Item) -> bool {
        if self.shared.depth.load(Ordering::Relaxed) >= self.hard_items {
            self.shared.control_drops.fetch_add(1, Ordering::Relaxed);
            return false;
        }
        self.admit(item)
    }

    pub fn depth(&self) -> usize {
        self.shared.depth.load(Ordering::Relaxed)
    }
}

pub enum Recv {
    Item(Item),
    Timeout,
    Closed,
}

impl Consumer {
    fn took(&self, item: &Item) {
        self.shared.depth.fetch_sub(1, Ordering::Relaxed);
        self.shared
            .bytes
            .fetch_sub(item.payload.len(), Ordering::Relaxed);
    }

    pub fn recv_timeout(&self, d: Duration) -> Recv {
        match self.rx.recv_timeout(d) {
            Ok(i) => {
                self.took(&i);
                Recv::Item(i)
            }
            Err(RecvTimeoutError::Timeout) => Recv::Timeout,
            Err(RecvTimeoutError::Disconnected) => Recv::Closed,
        }
    }

    pub fn try_recv(&self) -> Recv {
        match self.rx.try_recv() {
            Ok(i) => {
                self.took(&i);
                Recv::Item(i)
            }
            Err(TryRecvError::Empty) => Recv::Timeout,
            Err(TryRecvError::Disconnected) => Recv::Closed,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(n: usize) -> Item {
        Item {
            kind: KIND_WS_FRAME,
            conn_gen: 1,
            wall_ns: 0,
            mono_ns: 0,
            payload: vec![0u8; n],
            market: None,
        }
    }

    #[test]
    fn frames_are_dropped_and_counted_when_full_and_never_block() {
        let (p, c) = queue(3, 1 << 20);
        assert!(p.push_frame(frame(10)));
        assert!(p.push_frame(frame(10)));
        assert!(p.push_frame(frame(10)));
        assert!(!p.push_frame(frame(10)));
        assert!(!p.push_frame(frame(10)));
        assert_eq!(p.shared.drops_total.load(Ordering::Relaxed), 2);
        assert_eq!(p.shared.drops_pending.load(Ordering::Relaxed), 2);
        assert_eq!(p.depth(), 3);
        // control records still go through
        let mut q = frame(5);
        q.kind = crate::tape::KIND_QUALITY;
        assert!(p.push_control(q));
        assert_eq!(p.depth(), 4);
        // draining frees space
        assert!(matches!(c.try_recv(), Recv::Item(_)));
        assert_eq!(p.depth(), 3);
        assert!(!p.push_frame(frame(1)));
        assert!(matches!(c.try_recv(), Recv::Item(_)));
        assert!(p.push_frame(frame(1)));
    }

    #[test]
    fn byte_cap_applies_too_and_order_is_fifo() {
        let (p, c) = queue(1000, 100);
        assert!(p.push_frame(frame(60)));
        assert!(!p.push_frame(frame(60)));
        assert!(p.push_frame(frame(40)));
        let mut order = Vec::new();
        while let Recv::Item(i) = c.try_recv() {
            order.push(i.payload.len());
        }
        assert_eq!(order, [60, 40]);
        assert_eq!(p.shared.bytes.load(Ordering::Relaxed), 0);
        assert!(matches!(
            c.recv_timeout(Duration::from_millis(1)),
            Recv::Timeout
        ));
        drop(p);
        assert!(matches!(
            c.recv_timeout(Duration::from_millis(1)),
            Recv::Closed
        ));
    }
}
